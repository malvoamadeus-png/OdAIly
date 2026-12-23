from __future__ import annotations

import os
import threading
import time
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from packages.common.config import (
    ExternalMediaAlertSettings,
    XProcessingSettings,
)
from packages.common.heartbeat import HeartbeatThrottle
from packages.common.paths import ensure_runtime_dirs, get_paths
from packages.external_media_alert import create_external_media_alert_repository
from packages.external_media_alert.models import (
    AI_SOURCE_ALERT_TASK_SOURCE,
    ALERT_TASK_SOURCE,
    MAINSTREAM_MEDIA_TASK_SOURCE,
)
from packages.external_media_alert.worker import ExternalMediaAlertWorker, HandledStageError as AlertHandledStageError
from packages.x_capture.repository import create_x_capture_repository
from packages.x_processing.models import (
    AI_SOURCE,
    BINANCE_SQUARE_SOURCE,
    COMPETITOR_SOURCES,
    EVENT_TRACKING_SOURCE,
    HYPERLIQUID_SOURCE,
    JIN10_SOURCE,
    MSX_SOURCE,
    NON_MAINSTREAM_MEDIA_SOURCE,
    SEARCH_FIRST_SOURCES,
    TaskRecord,
    is_scheduled_jin10_task,
)
from packages.x_processing.repository import create_x_processing_repository
from packages.x_processing.odaily_reference_source import fetch_odaily_reference_documents_from_api
from packages.x_processing.searcher import SearchCache
from packages.x_processing import XProcessingWorker

from .queue import LocalPipelineJob


X_TERMINAL_STATUSES: set[str] = {
    "auto_published",
    "ready_review",
    "event_tracking_cancelled",
    "discarded",
    "duplicate",
    "expired",
    "legacy_skipped",
}

X_FAILURE_STATUSES: set[str] = {
    "judge_failed",
    "search_failed",
    "write_failed",
    "format_failed",
    "publisher_failed",
}

X_PROCESSING_STATUSES: set[str] = {
    "judging",
    "deduping",
    "writing",
    "formatting",
    "publishing",
}

ALERT_TERMINAL_STATUSES: set[str] = {
    "discarded",
    "duplicate",
    "notified",
    "legacy_skipped",
}


@dataclass(frozen=True)
class LocalPipelineRunResult:
    task_id: int
    status: str
    message: str


class LocalPipelineProcessor:
    def __init__(
        self,
        *,
        database_url: str | None,
        x_settings: XProcessingSettings,
        alert_settings: ExternalMediaAlertSettings,
        worker_id_suffix: str | None = None,
        search_stage_lock: threading.Lock | None = None,
    ) -> None:
        self.database_url = database_url
        self.paths = get_paths()
        ensure_runtime_dirs(self.paths)
        self.x_repository = create_x_processing_repository(database_url)
        self.alert_repository = create_external_media_alert_repository(database_url)
        self.x_capture_repository = create_x_capture_repository(database_url)
        self.x_settings = x_settings
        self.alert_settings = alert_settings
        suffix = f"-{worker_id_suffix.strip()}" if worker_id_suffix and worker_id_suffix.strip() else ""
        self.worker_id = f"local_pipeline-{os.getpid()}{suffix}"
        self._search_stage_lock = search_stage_lock
        self._heartbeat_lock = threading.Lock()
        self._x_workers: dict[str, XProcessingWorker] = {}
        self._alert_workers: dict[str, ExternalMediaAlertWorker] = {}
        if self.paths.searcher_cache_path is None:
            raise ValueError("searcher cache path is not configured")
        self._search_cache = SearchCache(self.paths.searcher_cache_path)
        self._search_cache_warmer_stop = threading.Event()
        self._search_cache_warmer_thread: threading.Thread | None = None
        self._search_cache_last_maintenance_monotonic = 0.0
        self._heartbeat = HeartbeatThrottle(
            component="local_pipeline",
            worker_id=self.worker_id,
            writer=lambda component, worker_id, status, success, error, metadata: self.x_repository.record_worker_heartbeat(
                component=component,
                worker_id=worker_id,
                status=status,
                success=success,
                error=error,
                metadata=metadata,
            ),
        )

    def init_remote_schema(self) -> None:
        self.x_capture_repository.init_schema()
        self.x_repository.init_schema()
        self.x_repository.seed_prompt_templates(root_dir=self.paths.root_dir)
        self.alert_repository.init_schema()

    def start_background_tasks(self) -> None:
        if self._search_cache_warmer_thread is not None and self._search_cache_warmer_thread.is_alive():
            return
        self._search_cache_warmer_stop.clear()
        self._search_cache_warmer_thread = threading.Thread(
            target=self._run_search_cache_warmer,
            name="search-cache-warmer",
            daemon=True,
        )
        self._search_cache_warmer_thread.start()

    def stop_background_tasks(self) -> None:
        self._search_cache_warmer_stop.set()
        thread = self._search_cache_warmer_thread
        if thread is not None:
            thread.join(timeout=5)

    def warm_search_cache_once(self) -> int:
        since = datetime.now(UTC) - timedelta(hours=self.x_settings.search_window_hours)
        try:
            documents = fetch_odaily_reference_documents_from_api(
                since=since,
                timeout_seconds=self.x_settings.request_timeout_seconds,
            )
        except Exception as exc:
            print(f"[odaily] search cache warm odaily api failed; fallback=local-sqlite error={exc}")
            documents = self.x_repository.list_odaily_reference_documents(since=since)
        self._search_cache.upsert_documents(documents)
        return len(documents)

    def _run_search_cache_warmer(self) -> None:
        interval_seconds = self.x_settings.search_cache_refresh_seconds
        while not self._search_cache_warmer_stop.is_set():
            try:
                count = self.warm_search_cache_once()
                self._maintain_search_cache_if_due()
                self.record_heartbeat(
                    success=True,
                    error=None,
                    metadata={"search_cache_warm": True, "odaily_reference_count": count},
                )
            except Exception as exc:
                print(f"[odaily] search cache warm failed: {exc}")
                self.record_heartbeat(
                    success=False,
                    error=str(exc),
                    metadata={"search_cache_warm": True},
                )
            self._search_cache_warmer_stop.wait(interval_seconds)

    def _maintain_search_cache_if_due(self) -> None:
        now = time.monotonic()
        if (
            self._search_cache_last_maintenance_monotonic > 0
            and now - self._search_cache_last_maintenance_monotonic
            < self.x_settings.search_cache_cleanup_interval_seconds
        ):
            return
        result = self._search_cache.maintain(
            dry_run=False,
            short_retention_days=self.x_settings.search_cache_short_retention_days,
            reference_retention_days=self.x_settings.search_cache_reference_retention_days,
            convert_legacy=False,
            compact=False,
        )
        self._search_cache_last_maintenance_monotonic = now
        print(
            "[odaily] search cache maintenance "
            f"deleted_documents={result.deleted_documents} "
            f"deleted_embeddings={result.deleted_embeddings}"
        )

    def process(self, job: LocalPipelineJob) -> LocalPipelineRunResult:
        if job.job_type == "write_flow":
            return self._process_write_flow(job)
        if job.job_type == "alert_only":
            return self._process_alert_only(job)
        raise ValueError(f"unknown local pipeline job_type: {job.job_type}")

    def record_heartbeat(self, *, success: bool, error: str | None, metadata: dict | None = None) -> None:
        with self._heartbeat_lock:
            self._heartbeat.send(
                status="ok" if success else "failed",
                success=success,
                error=error,
                metadata=metadata or {},
            )

    def _stage_lock(self, stage: str):
        if stage == "search" and self._search_stage_lock is not None:
            return self._search_stage_lock
        return nullcontext()

    def _process_write_flow(self, job: LocalPipelineJob) -> LocalPipelineRunResult:
        self.x_repository.ensure_pipeline(job.task_id)
        task = self.x_repository.get_task(job.task_id)
        if task.status in X_TERMINAL_STATUSES:
            return LocalPipelineRunResult(task.id, task.status, f"stopped at {task.status}")
        task = self._x_worker("judge_crypto")._resolve_task_author_name(task)
        sequence = self._remaining_write_flow_sequence(task)
        for stage in sequence:
            with self._stage_lock(stage):
                task = self.x_repository.get_task(job.task_id)
                if task.status in X_TERMINAL_STATUSES:
                    return LocalPipelineRunResult(task.id, task.status, f"stopped at {task.status}")
                worker = self._x_worker(stage)
                claimed_task = self.x_repository.claim_task_by_id(
                    stage,  # type: ignore[arg-type]
                    task_id=task.id,
                    worker_id=worker.worker_id,
                )
                if claimed_task is None:
                    current = self.x_repository.get_task(task.id)
                    if current.status in X_TERMINAL_STATUSES:
                        return LocalPipelineRunResult(current.id, current.status, f"stopped at {current.status}")
                    if current.status in X_FAILURE_STATUSES:
                        raise RuntimeError(
                            f"task {task.id} stage {stage} failed task could not be reclaimed; "
                            f"current_status={current.status}"
                        )
                    if current.status not in X_PROCESSING_STATUSES:
                        raise RuntimeError(
                            f"task {task.id} stage {stage} is not eligible for claim; "
                            f"current_status={current.status}"
                        )
                    raise RuntimeError(
                        f"task {task.id} stage {stage} is owned by another worker; current_status={current.status}"
                    )
                task = worker._resolve_task_author_name(claimed_task)
                if worker._expire_task_if_stale(task):
                    task = self.x_repository.get_task(job.task_id)
                    return LocalPipelineRunResult(task.id, task.status, "expired")
                result = worker.process_claimed_task(task)
                if result.failed:
                    task = self.x_repository.get_task(job.task_id)
                    raise RuntimeError(result.message or task.status)
        task = self.x_repository.get_task(job.task_id)
        return LocalPipelineRunResult(task.id, task.status, "write_flow completed")

    def _process_alert_only(self, job: LocalPipelineJob) -> LocalPipelineRunResult:
        self.alert_repository.ensure_pipeline(job.task_id)
        task = self.alert_repository.get_task(job.task_id)
        if task.status in ALERT_TERMINAL_STATUSES:
            return LocalPipelineRunResult(task.id, task.status, f"stopped at {task.status}")
        for stage in self._remaining_alert_sequence(task.status):
            with self._stage_lock(stage):
                task = self.alert_repository.get_task(job.task_id)
                if task.status in ALERT_TERMINAL_STATUSES:
                    return LocalPipelineRunResult(task.id, task.status, f"stopped at {task.status}")
                worker = self._alert_worker(stage)
                claimed_task = self.alert_repository.claim_task_by_id(
                    stage, task_id=task.id, worker_id=worker.worker_id,
                )
                if claimed_task is None or claimed_task.id != task.id:
                    raise RuntimeError(f"task {task.id} stage {stage} could not be claimed")
                try:
                    result = worker.process_claimed_task(claimed_task)
                    if result.failed:
                        raise RuntimeError(result.message)
                except AlertHandledStageError as exc:
                    task = self.alert_repository.get_task(job.task_id)
                    raise RuntimeError(str(exc) or task.status) from exc
        task = self.alert_repository.get_task(job.task_id)
        return LocalPipelineRunResult(task.id, task.status, "alert_only completed")

    def _write_flow_sequence(self, task: TaskRecord) -> list[str]:
        if task.source == HYPERLIQUID_SOURCE:
            return ["search", "write", "format_publish", "publish"]
        if task.source == EVENT_TRACKING_SOURCE:
            # Event tracking already made the only allowed initial judgment:
            # an official post with material progress. It must still pass the
            # shared full-site searcher before writing and publication.
            return ["search", "write", "format_publish", "publish"]
        if task.source in {"x", BINANCE_SQUARE_SOURCE}:
            judge_stage = "judge_ai" if bool(task.metadata.get("x_account_is_ai_source")) else "judge_crypto"
            return [judge_stage, "search", "write", "format_publish", "publish"]
        if task.source == AI_SOURCE:
            if bool(task.metadata.get("equity_jury_direct_publish")):
                # 3-model equity jury already made the admission decision;
                # still run full-site dedup (search) before writing and direct publish.
                return ["search", "write", "format_publish", "publish"]
            return ["search", "judge_ai", "write", "format_publish", "publish"]
        if is_scheduled_jin10_task(task):
            return ["search", "format_publish", "publish"]
        if task.source == JIN10_SOURCE:
            return ["judge_jin10", "search", "write", "format_publish", "publish"]
        if task.source == NON_MAINSTREAM_MEDIA_SOURCE or task.source == MSX_SOURCE or task.source in COMPETITOR_SOURCES or task.source in SEARCH_FIRST_SOURCES:
            return ["search", "judge_crypto", "write", "format_publish", "publish"]
        return ["judge_crypto", "search", "write", "format_publish", "publish"]

    def _remaining_write_flow_sequence(self, task: TaskRecord) -> list[str]:
        sequence = self._write_flow_sequence(task)
        next_stage = self._write_flow_next_stage(task.status, sequence)
        if next_stage is None:
            return sequence
        try:
            return sequence[sequence.index(next_stage) :]
        except ValueError:
            return sequence

    def _write_flow_next_stage(self, status: str, sequence: list[str]) -> str | None:
        if status == "pending":
            return sequence[0]
        if status == "judging":
            for judge_stage in ("judge_crypto", "judge_ai", "judge_jin10", "judge"):
                if judge_stage in sequence:
                    return judge_stage
            return sequence[0]
        if status == "judged":
            return "search" if "search" in sequence else "write"
        if status == "deduping":
            return "search"
        if status == "searched":
            search_index = sequence.index("search") if "search" in sequence else -1
            for judge_stage in ("judge_crypto", "judge_ai", "judge_jin10", "judge"):
                if judge_stage in sequence and sequence.index(judge_stage) > search_index:
                    return judge_stage
            return "write"
        if status in {"deduped", "writing"}:
            return "write"
        if status in {"written", "formatting"}:
            return "format_publish"
        if status in {"publisher_pending", "publishing"}:
            return "publish"
        if status == "judge_failed":
            for judge_stage in ("judge_crypto", "judge_ai", "judge_jin10", "judge"):
                if judge_stage in sequence:
                    return judge_stage
            return sequence[0]
        if status == "search_failed":
            return "search"
        if status == "write_failed":
            return "write"
        if status == "format_failed":
            return "format_publish"
        if status == "publisher_failed":
            return "publish"
        return None

    def _remaining_alert_sequence(self, status: str) -> list[str]:
        sequence = ["domain_judge", "search", "notify"]
        if status in {"pending", "classifying"}:
            return sequence
        if status in {"classified", "deduping"}:
            return sequence[1:]
        if status in {"deduped", "notifying"}:
            return sequence[2:]
        if status == "domain_failed":
            return sequence
        if status == "search_failed":
            return sequence[1:]
        if status == "notify_failed":
            return sequence[2:]
        return sequence

    def _x_worker(self, stage: str) -> XProcessingWorker:
        worker = self._x_workers.get(stage)
        if worker is None:
            worker = XProcessingWorker(
                stage=stage,  # type: ignore[arg-type]
                repository=self.x_repository,
                settings=self.x_settings,
                x_capture_repository=self.x_capture_repository,
                worker_id=f"{self.worker_id}-{stage}",
            )
            self._x_workers[stage] = worker
        return worker

    def _alert_worker(self, stage: str) -> ExternalMediaAlertWorker:
        worker = self._alert_workers.get(stage)
        if worker is None:
            worker = ExternalMediaAlertWorker(
                stage=stage,  # type: ignore[arg-type]
                repository=self.alert_repository,
                settings=self.alert_settings,
                worker_id=f"{self.worker_id}-{stage}",
            )
            self._alert_workers[stage] = worker
        return worker


def is_alert_source(source: str) -> bool:
    return source in {ALERT_TASK_SOURCE, AI_SOURCE_ALERT_TASK_SOURCE, MAINSTREAM_MEDIA_TASK_SOURCE}
