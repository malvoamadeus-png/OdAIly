from __future__ import annotations

import json
import os
import signal
import threading
import time
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - production runs on Linux
    fcntl = None  # type: ignore[assignment]

from packages.common.config import (
    load_external_media_alert_settings,
    load_local_pipeline_settings,
    load_x_processing_settings,
)
from packages.common.paths import ensure_runtime_dirs, get_paths

from .processor import LocalPipelineProcessor
from .queue import EQUITY_FAST_LANE, LocalPipelineQueue
from .postgres_queue import create_local_pipeline_queue


class LocalPipelineInstanceLock:
    """Keep an orphaned server process from overlapping a new instance."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle: Any | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+", encoding="ascii")
        if fcntl is not None:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                handle.seek(0)
                owner_pid = handle.read().strip() or "unknown"
                handle.close()
                raise RuntimeError(
                    f"local pipeline instance already running; owner_pid={owner_pid} lock={self.path}"
                ) from exc
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n")
        handle.flush()
        self._handle = handle

    def release(self) -> None:
        handle = self._handle
        self._handle = None
        if handle is None:
            return
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


class LocalPipelineService:
    def __init__(
        self,
        *,
        queue: LocalPipelineQueue,
        processor: LocalPipelineProcessor,
        fast_processors: list[LocalPipelineProcessor] | None = None,
    ) -> None:
        self.queue = queue
        self.processor = processor
        self.fast_processors = list(fast_processors or [])
        self._wake_event = threading.Event()
        self._fast_wake_cond = threading.Condition()
        self._fast_wake_seq = 0
        self._stop_event = threading.Event()
        self._accepting = threading.Event()
        self._worker_lock = threading.Lock()
        self._enqueue_lock = threading.Lock()
        self._claim_gate_cond = threading.Condition()
        self._active_claims = 0
        self._heartbeat_lock = threading.Lock()
        self._worker_thread: threading.Thread | None = None
        self._fast_worker_threads: list[threading.Thread | None] = [None] * len(self.fast_processors)
        self._worker_restart_count = 0
        self._fast_worker_restart_count = 0
        self._last_worker_error: str | None = None
        self._fast_worker_errors: list[str | None] = [None] * len(self.fast_processors)
        self._last_stale_recovery = 0.0

    def start(self) -> None:
        self._accepting.set()
        if hasattr(self.processor, "init_remote_schema"):
            self.processor.init_remote_schema()
        if hasattr(self.processor, "start_background_tasks"):
            try:
                self.processor.start_background_tasks()
            except Exception as exc:
                print(f"[odaily] local pipeline background task start failed: {exc}")
                self._safe_record_heartbeat(
                    success=False,
                    error=str(exc),
                    metadata={"background_task_start_failed": True},
                )
        self._ensure_worker_running()

    def stop(self) -> None:
        self.begin_shutdown()
        worker = self._worker_thread
        if worker is not None:
            worker.join()
        for fast_thread in self._fast_worker_threads:
            if fast_thread is not None:
                fast_thread.join()
        if hasattr(self.processor, "stop_background_tasks"):
            self.processor.stop_background_tasks()

    def begin_shutdown(self) -> None:
        with self._enqueue_lock:
            self._accepting.clear()
        with self._claim_gate_cond:
            self._stop_event.set()
            while self._active_claims > 0:
                self._claim_gate_cond.wait(timeout=0.1)
        self._wake_event.set()
        with self._fast_wake_cond:
            self._fast_wake_seq += 1
            self._fast_wake_cond.notify_all()

    def enqueue(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._enqueue_lock:
            if not self._accepting.is_set():
                raise RuntimeError("local pipeline is shutting down")
            return self._enqueue_accepted(payload)

    def _enqueue_accepted(self, payload: dict[str, Any]) -> dict[str, Any]:
        job_type = str(payload.get("job_type") or "").strip()
        source = str(payload.get("source") or "").strip()
        source_item_id = str(payload.get("source_item_id") or "").strip()
        try:
            task_id = int(payload.get("task_id"))
        except (TypeError, ValueError) as exc:
            raise ValueError("task_id is required") from exc
        if job_type not in {"write_flow", "alert_only"}:
            raise ValueError("job_type must be write_flow or alert_only")
        if not source or not source_item_id:
            raise ValueError("source and source_item_id are required")
        job_payload = payload.get("payload") if isinstance(payload.get("payload"), dict) else {}
        job = self.queue.enqueue(
            job_type=job_type,  # type: ignore[arg-type]
            task_id=task_id,
            source=source,
            source_item_id=source_item_id,
            payload=job_payload,
        )
        self._ensure_worker_running()
        if self.fast_processors and str(job_payload.get("priority_lane") or "") == EQUITY_FAST_LANE:
            with self._fast_wake_cond:
                self._fast_wake_seq += 1
                self._fast_wake_cond.notify(1)
        else:
            self._wake_event.set()
        return {"id": job.id, "status": job.status, "storage_epoch": job.storage_epoch}

    def _active_worker_ids(self) -> tuple[str, ...]:
        return tuple(
            dict.fromkeys(
                worker_id
                for worker_id in (self.processor.worker_id, *(proc.worker_id for proc in self.fast_processors))
                if worker_id
            )
        )

    def _claim_job_guarded(
        self,
        *,
        worker_id: str,
        lane: str | None = None,
        exclude_lanes: tuple[str, ...] = (),
    ):
        with self._claim_gate_cond:
            if self._stop_event.is_set():
                return None
            self._active_claims += 1
        try:
            if lane is not None:
                return self.queue.claim_next(worker_id=worker_id, lane=lane)
            if exclude_lanes:
                return self.queue.claim_next(worker_id=worker_id, exclude_lanes=exclude_lanes)
            return self.queue.claim_next(worker_id=worker_id)
        finally:
            with self._claim_gate_cond:
                self._active_claims -= 1
                if self._active_claims == 0:
                    self._claim_gate_cond.notify_all()

    def health(self) -> dict[str, Any]:
        worker = self._worker_thread
        worker_alive = worker is not None and worker.is_alive()
        fast_workers_alive = sum(1 for t in self._fast_worker_threads if t is not None and t.is_alive())
        fast_all_alive = fast_workers_alive == len(self.fast_processors)
        accepting = self._accepting.is_set()
        queue_stats = self._safe_queue_stats()
        inflight = int(queue_stats.get("running", 0))
        state = "accepting" if accepting else "draining" if inflight else "stopped"
        fast_errors = list(self._fast_worker_errors)
        last_fast_error = next((err for err in fast_errors if err), None)
        return {
            "ok": worker_alive and fast_all_alive and accepting,
            "state": state,
            "storage_epoch": self.queue.storage_epoch,
            "queue": queue_stats,
            "queue_by_epoch": self.queue.stats_by_epoch(),
            "queue_by_lane": self._safe_queue_stats_by_lane(),
            "worker_alive": worker_alive,
            "fast_worker_count": len(self.fast_processors),
            "fast_workers_alive": fast_workers_alive,
            "fast_worker_restarts": self._fast_worker_restart_count,
            "last_fast_worker_error": last_fast_error,
            "fast_worker_errors": fast_errors,
            "accepting": accepting,
            "draining": not accepting and inflight > 0,
            "inflight": inflight,
            "worker_restarts": self._worker_restart_count,
            "last_worker_error": self._last_worker_error,
        }

    def _run_worker(self) -> None:
        print("[odaily] local pipeline worker started")
        while not self._stop_event.is_set():
            try:
                self._run_worker_once()
                continue
            except Exception as exc:
                self._last_worker_error = str(exc)
                print(f"[odaily] local pipeline worker loop error: {exc}")
                self._safe_record_heartbeat(
                    success=False,
                    error=str(exc),
                    metadata={"worker_loop_error": True},
                )
            self._wake_event.wait(5)
            self._wake_event.clear()

    def _run_worker_once(self) -> None:
        now_monotonic = time.monotonic()
        if now_monotonic - self._last_stale_recovery >= 60:
            recovery_kwargs: dict[str, Any] = {
                "stale_before": datetime.now(UTC) - timedelta(minutes=30),
                "exclude_worker_id": self.processor.worker_id,
            }
            if self.fast_processors:
                recovery_kwargs["exclude_worker_ids"] = self._active_worker_ids()
            recovered = self.queue.requeue_stale_running_jobs(**recovery_kwargs)
            self._last_stale_recovery = now_monotonic
            if recovered:
                print(f"[odaily] local pipeline recovered abandoned jobs count={recovered}")
        exclude_lanes = (EQUITY_FAST_LANE,) if self.fast_processors else ()
        job = self._claim_job_guarded(worker_id=self.processor.worker_id, exclude_lanes=exclude_lanes)
        if job is None:
            if self._stop_event.is_set():
                return
            self._safe_record_heartbeat(success=True, error=None, metadata={"idle": True, "queue": self._safe_queue_stats()})
            self._wake_event.wait(5)
            self._wake_event.clear()
            return
        try:
            result = self.processor.process(job)
        except Exception as exc:
            updated = self.queue.mark_failed(
                job.id,
                error=str(exc),
                attempt_count=job.attempt_count,
                lease_token=job.lease_token,
            )
            if updated is False:
                print(f"[odaily] local pipeline ignored failure from expired lease job_id={job.id}")
                return
            self._safe_record_heartbeat(
                success=False,
                error=str(exc),
                metadata={"job_id": job.id, "task_id": job.task_id, "job_type": job.job_type},
            )
            print(f"[odaily] local pipeline failed job_id={job.id} task_id={job.task_id} error={exc}")
            return
        updated = self.queue.mark_succeeded(job.id, lease_token=job.lease_token)
        if updated is False:
            print(f"[odaily] local pipeline ignored completion from expired lease job_id={job.id}")
            return
        self._last_worker_error = None
        self._safe_record_heartbeat(
            success=True,
            error=None,
            metadata={
                "job_id": job.id,
                "task_id": result.task_id,
                "job_type": job.job_type,
                "task_status": result.status,
                "message": result.message,
            },
        )
        print(
            "[odaily] local pipeline completed "
            f"job_id={job.id} task_id={result.task_id} status={result.status} message={result.message}"
        )

    def _run_fast_worker(self, idx: int, processor: LocalPipelineProcessor) -> None:
        print(f"[odaily] local pipeline equity_fast worker started idx={idx} worker_id={processor.worker_id}")
        while not self._stop_event.is_set():
            with self._fast_wake_cond:
                seen_seq = self._fast_wake_seq
            try:
                had_job = self._run_fast_worker_once(idx, processor)
                if had_job:
                    continue
            except Exception as exc:
                self._fast_worker_errors[idx] = str(exc)
                print(f"[odaily] local pipeline equity_fast worker loop error idx={idx}: {exc}")
                self._safe_record_heartbeat(
                    success=False,
                    error=str(exc),
                    metadata={
                        "worker_loop_error": True,
                        "lane": EQUITY_FAST_LANE,
                        "fast_worker_idx": idx,
                        "worker_id": processor.worker_id,
                    },
                )
            with self._fast_wake_cond:
                if not self._stop_event.is_set() and self._fast_wake_seq == seen_seq:
                    self._fast_wake_cond.wait(timeout=5.0)

    def _run_fast_worker_once(self, idx: int, processor: LocalPipelineProcessor) -> bool:
        job = self._claim_job_guarded(worker_id=processor.worker_id, lane=EQUITY_FAST_LANE)
        if job is None:
            return False
        try:
            result = processor.process(job)
        except Exception as exc:
            updated = self.queue.mark_failed(
                job.id,
                error=str(exc),
                attempt_count=job.attempt_count,
                lease_token=job.lease_token,
            )
            if updated is False:
                print(f"[odaily] local pipeline equity_fast ignored failure from expired lease job_id={job.id}")
                return True
            self._fast_worker_errors[idx] = str(exc)
            self._safe_record_heartbeat(
                success=False,
                error=str(exc),
                metadata={
                    "lane": EQUITY_FAST_LANE,
                    "fast_worker_idx": idx,
                    "worker_id": processor.worker_id,
                    "job_id": job.id,
                    "task_id": job.task_id,
                    "job_type": job.job_type,
                },
            )
            print(f"[odaily] local pipeline equity_fast failed job_id={job.id} task_id={job.task_id} error={exc}")
            return True
        updated = self.queue.mark_succeeded(job.id, lease_token=job.lease_token)
        if updated is False:
            print(f"[odaily] local pipeline equity_fast ignored completion from expired lease job_id={job.id}")
            return True
        self._fast_worker_errors[idx] = None
        self._safe_record_heartbeat(
            success=True,
            error=None,
            metadata={
                "lane": EQUITY_FAST_LANE,
                "fast_worker_idx": idx,
                "worker_id": processor.worker_id,
                "job_id": job.id,
                "task_id": result.task_id,
                "job_type": job.job_type,
                "task_status": result.status,
                "message": result.message,
            },
        )
        print(
            "[odaily] local pipeline equity_fast completed "
            f"job_id={job.id} task_id={result.task_id} status={result.status} message={result.message}"
        )
        return True

    def _ensure_worker_running(self) -> None:
        if self._stop_event.is_set():
            return
        with self._worker_lock:
            if self._worker_thread is None or not self._worker_thread.is_alive():
                if self._worker_thread is not None:
                    self._worker_restart_count += 1
                    print("[odaily] local pipeline worker restarting")
                self._worker_thread = threading.Thread(target=self._run_worker, name="local-pipeline-worker", daemon=False)
                self._worker_thread.start()
            for idx, fast_proc in enumerate(self.fast_processors):
                thread = self._fast_worker_threads[idx]
                if thread is not None and thread.is_alive():
                    continue
                if thread is not None:
                    self._fast_worker_restart_count += 1
                    print(f"[odaily] local pipeline equity_fast worker restarting idx={idx}")
                new_thread = threading.Thread(
                    target=self._run_fast_worker,
                    args=(idx, fast_proc),
                    name=f"local-pipeline-equity-fast-{idx}",
                    daemon=False,
                )
                self._fast_worker_threads[idx] = new_thread
                new_thread.start()

    def _safe_queue_stats(self) -> dict[str, int]:
        try:
            return self.queue.stats()
        except Exception as exc:
            print(f"[odaily] local pipeline queue stats failed: {exc}")
            return {}

    def _safe_queue_stats_by_lane(self) -> dict[str, dict[str, int]]:
        fn = getattr(self.queue, "stats_by_lane", None)
        if not callable(fn):
            return {}
        try:
            return fn()
        except Exception as exc:
            print(f"[odaily] local pipeline queue stats by lane failed: {exc}")
            return {}

    def _safe_record_heartbeat(self, *, success: bool, error: str | None, metadata: dict[str, Any]) -> None:
        try:
            queue_stats = self._safe_queue_stats()
            heartbeat_metadata = {
                **metadata,
                "queue": queue_stats,
                "queue_by_lane": self._safe_queue_stats_by_lane(),
                "queue_exhausted_count": queue_stats.get("exhausted", 0),
            }
            if queue_stats.get("exhausted", 0):
                heartbeat_metadata["queue_exhausted_jobs"] = self.queue.list_exhausted_jobs(limit=5)
            with self._heartbeat_lock:
                self.processor.record_heartbeat(success=success, error=error, metadata=heartbeat_metadata)
        except Exception as exc:
            print(f"[odaily] local pipeline heartbeat write failed: {exc}")


class LocalPipelineHTTPServer(ThreadingHTTPServer):
    service: LocalPipelineService


class LocalPipelineHandler(BaseHTTPRequestHandler):
    server: LocalPipelineHTTPServer

    def do_GET(self) -> None:
        if self.path != "/health":
            self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
            return
        self._send_json(self.server.service.health())

    def do_POST(self) -> None:
        if self.path != "/pipeline/jobs":
            self._send_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)
            return
        try:
            payload = self._read_json()
            result = self.server.service.enqueue(payload)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        self._send_json(result, status=HTTPStatus.CREATED)

    def log_message(self, format: str, *args: Any) -> None:
        print("[odaily] local-pipeline " + format % args)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        payload = json.loads(raw or "{}")
        if not isinstance(payload, dict):
            raise ValueError("request body must be a JSON object")
        return payload

    def _send_json(self, payload: dict[str, Any], *, status: HTTPStatus = HTTPStatus.OK) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def run_local_pipeline_server(
    *,
    database_url: str | None,
    host: str = "127.0.0.1",
    port: int = 8776,
    queue_path: Path | None = None,
) -> None:
    paths = get_paths()
    ensure_runtime_dirs(paths)
    instance_lock = LocalPipelineInstanceLock(paths.runtime_dir / "local_pipeline.lock")
    instance_lock.acquire()
    try:
        settings = load_local_pipeline_settings()
        queue = create_local_pipeline_queue(
            queue_path or paths.runtime_dir / "local_pipeline.sqlite",
            max_attempts=settings.max_attempts,
        )
        requeued = queue.requeue_stale_running_jobs(stale_before=datetime.now(UTC) - timedelta(minutes=30))
        x_settings = load_x_processing_settings()
        alert_settings = load_external_media_alert_settings()
        search_stage_lock = threading.Lock()
        processor = LocalPipelineProcessor(
            database_url=database_url,
            x_settings=x_settings,
            alert_settings=alert_settings,
            search_stage_lock=search_stage_lock,
        )
        fast_processors = [
            LocalPipelineProcessor(
                database_url=database_url,
                x_settings=x_settings,
                alert_settings=alert_settings,
                worker_id_suffix=f"equity_fast-{idx}",
                search_stage_lock=search_stage_lock,
            )
            for idx in range(settings.equity_fast_workers)
        ]
        service = LocalPipelineService(queue=queue, processor=processor, fast_processors=fast_processors)
        service.start()
        server = LocalPipelineHTTPServer((host, port), LocalPipelineHandler)
        server.service = service
        previous_term = signal.getsignal(signal.SIGTERM)
        previous_int = signal.getsignal(signal.SIGINT)

        def request_shutdown(_signum, _frame) -> None:
            service.begin_shutdown()
            threading.Thread(target=server.shutdown, name="local-pipeline-http-shutdown", daemon=True).start()

        signal.signal(signal.SIGTERM, request_shutdown)
        signal.signal(signal.SIGINT, request_shutdown)
        print(f"[odaily] local pipeline server listening on {host}:{port}")
        if requeued:
            print(f"[odaily] local pipeline requeued stale running jobs count={requeued}")
        try:
            server.serve_forever()
        finally:
            service.stop()
            server.server_close()
            signal.signal(signal.SIGTERM, previous_term)
            signal.signal(signal.SIGINT, previous_int)
    finally:
        instance_lock.release()
