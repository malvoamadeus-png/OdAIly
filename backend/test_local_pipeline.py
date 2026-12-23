from __future__ import annotations

from datetime import UTC, datetime, timedelta
import sqlite3
import threading
import time

from packages.local_pipeline.queue import LocalPipelineQueue
from packages.local_pipeline.server import LocalPipelineService


class _Processor:
    worker_id = "test-worker"

    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    def init_remote_schema(self) -> None:
        self.calls.append("init_remote_schema")

    def start_background_tasks(self) -> None:
        self.calls.append("start_background_tasks")

    def record_heartbeat(self, *, success: bool, error: str | None, metadata: dict | None = None) -> None:
        return None


def test_local_pipeline_initializes_schema_before_starting_workers(monkeypatch) -> None:
    calls: list[str] = []
    processor = _Processor(calls)
    service = LocalPipelineService(queue=object(), processor=processor)  # type: ignore[arg-type]
    monkeypatch.setattr(service, "_ensure_worker_running", lambda: calls.append("ensure_worker"))

    service.start()

    assert calls == ["init_remote_schema", "start_background_tasks", "ensure_worker"]


def test_abandoned_job_recovery_excludes_current_worker_and_recent_jobs(tmp_path) -> None:
    queue = LocalPipelineQueue(tmp_path / 'queue.sqlite', storage_epoch='current')
    for n in range(1, 5):
        queue.enqueue(job_type='write_flow', task_id=n, source='x', source_item_id=str(n))
    old = (datetime.now(UTC) - timedelta(minutes=31)).isoformat()
    recent = datetime.now(UTC).isoformat()
    with sqlite3.connect(queue.path) as conn:
        for n, owner, locked, epoch in [(1, 'old-worker', old, 'current'), (2, 'current-worker', old, 'current'),
                                        (3, 'old-worker', recent, 'current'), (4, 'old-worker', old, 'other')]:
            conn.execute("UPDATE local_pipeline_jobs SET status='running',attempt_count=1,locked_by=?,locked_at=?,storage_epoch=? WHERE task_id=?", (owner, locked, epoch, n))
    count = queue.requeue_stale_running_jobs(stale_before=datetime.now(UTC)-timedelta(minutes=30), exclude_worker_id='current-worker')
    assert count == 1
    with sqlite3.connect(queue.path) as conn:
        states = conn.execute('SELECT task_id,status,locked_by FROM local_pipeline_jobs ORDER BY task_id').fetchall()
    assert states == [(1, 'failed', None), (2, 'running', 'current-worker'), (3, 'running', 'old-worker'), (4, 'running', 'old-worker')]


def test_worker_checks_for_abandoned_jobs_periodically(monkeypatch) -> None:
    class Queue:
        calls = []
        def requeue_stale_running_jobs(self, **kwargs):
            self.calls.append(kwargs)
            return 0
        def claim_next(self, **kwargs):
            return None
        def stats(self):
            return {}
    queue = Queue()
    service = LocalPipelineService(queue=queue, processor=_Processor([]))  # type: ignore[arg-type]
    monkeypatch.setattr(service._wake_event, 'wait', lambda _: None)
    service._run_worker_once()
    service._run_worker_once()
    assert len(queue.calls) == 1
    assert queue.calls[0]['exclude_worker_id'] == 'test-worker'


def test_stale_lease_cannot_complete_reclaimed_job(tmp_path) -> None:
    queue = LocalPipelineQueue(tmp_path / 'queue.sqlite', storage_epoch='current')
    queue.enqueue(job_type='write_flow', task_id=1, source='x', source_item_id='lease-test')

    first = queue.claim_next(worker_id='worker-a')
    assert first is not None and first.lease_token
    stale_before = datetime.now(UTC) + timedelta(seconds=1)
    assert queue.requeue_stale_running_jobs(stale_before=stale_before) == 1

    second = queue.claim_next(worker_id='worker-b')
    assert second is not None and second.lease_token != first.lease_token
    assert queue.mark_succeeded(first.id, lease_token=first.lease_token) is False
    assert queue.mark_succeeded(second.id, lease_token=second.lease_token) is True
    assert queue.stats() == {'succeeded': 1}


def test_shutdown_drains_active_job_and_rejects_new_enqueue(tmp_path) -> None:
    entered = threading.Event()
    release = threading.Event()
    ledger: list[str] = []

    class BlockingProcessor(_Processor):
        def process(self, job):
            entered.set()
            assert release.wait(5)
            ledger.append("external-result")
            return type("Result", (), {"task_id": job.task_id, "status": "published", "message": "done"})()

        def stop_background_tasks(self):
            ledger.append("background-stopped")

    queue = LocalPipelineQueue(tmp_path / "queue.sqlite", storage_epoch="drain")
    service = LocalPipelineService(queue=queue, processor=BlockingProcessor([]))  # type: ignore[arg-type]
    service.start()
    service.enqueue({"job_type": "write_flow", "task_id": 1, "source": "x", "source_item_id": "drain-1"})
    assert entered.wait(2)

    stopper = threading.Thread(target=service.stop)
    stopper.start()
    time.sleep(0.05)
    assert stopper.is_alive()
    health = service.health()
    assert health["ok"] is False
    assert health["state"] == "draining"
    assert health["accepting"] is False
    assert health["draining"] is True
    assert health["inflight"] == 1
    try:
        service.enqueue({"job_type": "write_flow", "task_id": 2, "source": "x", "source_item_id": "drain-2"})
    except RuntimeError as exc:
        assert "shutting down" in str(exc)
    else:
        raise AssertionError("shutdown must reject new jobs")

    release.set()
    stopper.join(2)
    assert not stopper.is_alive()
    assert ledger == ["external-result", "background-stopped"]
    assert queue.stats() == {"succeeded": 1}


def test_equity_fast_lane_bypasses_blocked_default_worker(tmp_path) -> None:
    slow_started = threading.Event()
    slow_release = threading.Event()
    fast_done = threading.Event()
    seen: list[tuple[str, int]] = []

    class SlowProcessor(_Processor):
        worker_id = "default-worker"

        def process(self, job):
            slow_started.set()
            assert slow_release.wait(5)
            seen.append(("default", job.task_id))
            return type("Result", (), {"task_id": job.task_id, "status": "published", "message": "ok"})()

    class FastProcessor(_Processor):
        def __init__(self, worker_id: str) -> None:
            super().__init__([])
            self.worker_id = worker_id

        def process(self, job):
            seen.append((self.worker_id, job.task_id))
            fast_done.set()
            return type("Result", (), {"task_id": job.task_id, "status": "auto_published", "message": "ok"})()

    queue = LocalPipelineQueue(tmp_path / "queue.sqlite", storage_epoch="lanes")
    service = LocalPipelineService(
        queue=queue,
        processor=SlowProcessor([]),  # type: ignore[arg-type]
        fast_processors=[FastProcessor("fast-0"), FastProcessor("fast-1")],  # type: ignore[list-item]
    )
    service.start()
    try:
        # Enqueue a blocking normal job first, then a fast-lane US equity job.
        service.enqueue({"job_type": "write_flow", "task_id": 10, "source": "non_mainstream_media", "source_item_id": "slow-1"})
        assert slow_started.wait(2)
        service.enqueue({
            "job_type": "write_flow",
            "task_id": 20,
            "source": "ai_source",
            "source_item_id": "fast-1",
            "payload": {"priority_lane": "equity_fast"},
        })
        # Fast lane must finish even while the default worker is still blocked!
        assert fast_done.wait(2)
        assert seen[0][1] == 20
        assert seen[0][0].startswith("fast-")
        health = service.health()
        assert health["fast_worker_count"] == 2
        assert health["fast_workers_alive"] == 2
        assert health["ok"] is True
        slow_release.set()
    finally:
        slow_release.set()
        service.stop()

    assert queue.stats() == {"succeeded": 2}
    assert ("default", 10) in seen


def test_equity_fast_lane_queue_claim_filtering(tmp_path) -> None:
    queue = LocalPipelineQueue(tmp_path / "queue.sqlite", storage_epoch="filter")
    queue.enqueue(job_type="write_flow", task_id=1, source="non_mainstream_media", source_item_id="normal-1")
    queue.enqueue(
        job_type="write_flow",
        task_id=2,
        source="ai_source",
        source_item_id="equity-1",
        payload={"priority_lane": "equity_fast"},
    )
    default_job = queue.claim_next(worker_id="default", exclude_lanes=("equity_fast",))
    assert default_job is not None and default_job.task_id == 1
    assert queue.claim_next(worker_id="default", exclude_lanes=("equity_fast",)) is None
    fast_job = queue.claim_next(worker_id="fast-0", lane="equity_fast")
    assert fast_job is not None and fast_job.task_id == 2
    assert queue.claim_next(worker_id="fast-0", lane="equity_fast") is None


def test_local_pipeline_client_forwards_priority_lane_payload(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class _Resp:
        def raise_for_status(self) -> None:
            return None

    def _fake_post(url: str, *, json: dict, timeout: float):
        captured["url"] = url
        captured["json"] = json
        captured["timeout"] = timeout
        return _Resp()

    monkeypatch.setattr("packages.local_pipeline.client.requests.post", _fake_post)
    from packages.local_pipeline.client import LocalPipelineClient

    LocalPipelineClient(base_url="http://127.0.0.1:9999").submit_job(
        job_type="write_flow",
        task_id=42,
        source="ai_source",
        source_item_id="https://example.com/pr",
        payload={"priority_lane": "equity_fast"},
    )
    assert captured["url"] == "http://127.0.0.1:9999/pipeline/jobs"
    assert captured["json"]["payload"] == {"priority_lane": "equity_fast"}


def test_requeue_stale_running_jobs_excludes_fast_workers(tmp_path, monkeypatch) -> None:
    queue = LocalPipelineQueue(tmp_path / "queue.sqlite", storage_epoch="multi-worker")
    for n in range(1, 5):
        queue.enqueue(job_type="write_flow", task_id=n, source="ai_source", source_item_id=f"item-{n}")
    old = (datetime.now(UTC) - timedelta(minutes=31)).isoformat()
    with sqlite3.connect(queue.path) as conn:
        rows = [
            (1, "old-dead-worker", old),
            (2, "default-worker", old),
            (3, "fast-0", old),
            (4, "fast-1", old),
        ]
        for task_id, owner, locked in rows:
            conn.execute(
                "UPDATE local_pipeline_jobs SET status='running', attempt_count=1, locked_by=?, locked_at=? WHERE task_id=?",
                (owner, locked, task_id),
            )

    class _NamedProcessor(_Processor):
        def __init__(self, worker_id: str) -> None:
            super().__init__([])
            self.worker_id = worker_id

    service = LocalPipelineService(
        queue=queue,
        processor=_NamedProcessor("default-worker"),  # type: ignore[arg-type]
        fast_processors=[_NamedProcessor("fast-0"), _NamedProcessor("fast-1")],  # type: ignore[list-item]
    )
    monkeypatch.setattr(service._wake_event, "wait", lambda _: None)
    # Trigger stale recovery only (avoid actually claiming task 1 after recovery)
    monkeypatch.setattr(service, "_claim_job_guarded", lambda **kwargs: None)
    service._run_worker_once()

    with sqlite3.connect(queue.path) as conn:
        states = conn.execute("SELECT task_id, status, locked_by FROM local_pipeline_jobs ORDER BY task_id").fetchall()
    assert states == [
        (1, "failed", None),
        (2, "running", "default-worker"),
        (3, "running", "fast-0"),
        (4, "running", "fast-1"),
    ]


def test_equity_fast_worker_zero_falls_back_to_default_worker(tmp_path) -> None:
    done = threading.Event()
    seen: list[int] = []

    class DefaultOnlyProcessor(_Processor):
        worker_id = "default-only"

        def process(self, job):
            seen.append(job.task_id)
            done.set()
            return type("Result", (), {"task_id": job.task_id, "status": "auto_published", "message": "ok"})()

    queue = LocalPipelineQueue(tmp_path / "queue.sqlite", storage_epoch="fallback")
    service = LocalPipelineService(
        queue=queue,
        processor=DefaultOnlyProcessor([]),  # type: ignore[arg-type]
        fast_processors=[],
    )
    service.start()
    try:
        service.enqueue({
            "job_type": "write_flow",
            "task_id": 77,
            "source": "ai_source",
            "source_item_id": "fast-fallback-1",
            "payload": {"priority_lane": "equity_fast"},
        })
        assert done.wait(2)
    finally:
        service.stop()

    assert seen == [77]
    assert queue.stats() == {"succeeded": 1}


def test_shutdown_drains_inflight_equity_fast_job(tmp_path) -> None:
    entered = threading.Event()
    release = threading.Event()
    ledger: list[str] = []

    class IdleDefault(_Processor):
        worker_id = "default-worker"

        def stop_background_tasks(self):
            ledger.append("background-stopped")

    class BlockingFast(_Processor):
        worker_id = "fast-0"

        def process(self, job):
            entered.set()
            assert release.wait(5)
            ledger.append(f"fast-done-{job.task_id}")
            return type("Result", (), {"task_id": job.task_id, "status": "auto_published", "message": "ok"})()

    queue = LocalPipelineQueue(tmp_path / "queue.sqlite", storage_epoch="fast-drain")
    service = LocalPipelineService(
        queue=queue,
        processor=IdleDefault([]),  # type: ignore[arg-type]
        fast_processors=[BlockingFast([])],  # type: ignore[list-item]
    )
    service.start()
    service.enqueue({
        "job_type": "write_flow",
        "task_id": 88,
        "source": "ai_source",
        "source_item_id": "fast-drain-1",
        "payload": {"priority_lane": "equity_fast"},
    })
    assert entered.wait(2)

    stopper = threading.Thread(target=service.stop)
    stopper.start()
    time.sleep(0.05)
    assert stopper.is_alive()
    health = service.health()
    assert health["draining"] is True
    assert health["inflight"] == 1
    assert health["queue_by_lane"] == {"equity_fast": {"running": 1}}

    release.set()
    stopper.join(2)
    assert not stopper.is_alive()
    assert ledger == ["fast-done-88", "background-stopped"]
    assert queue.stats() == {"succeeded": 1}


def test_fast_worker_failure_records_heartbeat_and_preserves_per_worker_errors(tmp_path) -> None:
    heartbeats: list[dict] = []
    fail_done = threading.Event()
    ok_done = threading.Event()

    class RecordingDefault(_Processor):
        worker_id = "default-worker"

        def record_heartbeat(self, *, success: bool, error: str | None, metadata: dict | None = None) -> None:
            heartbeats.append({"success": success, "error": error, "metadata": metadata or {}})

    class FailingFast(_Processor):
        worker_id = "fast-0"

        def process(self, job):
            fail_done.set()
            raise RuntimeError("fast-0 boom")

    class SucceedingFast(_Processor):
        worker_id = "fast-1"

        def process(self, job):
            ok_done.set()
            return type("Result", (), {"task_id": job.task_id, "status": "auto_published", "message": "ok"})()

    queue = LocalPipelineQueue(tmp_path / "queue.sqlite", storage_epoch="hb-fast")
    service = LocalPipelineService(
        queue=queue,
        processor=RecordingDefault([]),  # type: ignore[arg-type]
        fast_processors=[FailingFast([]), SucceedingFast([])],  # type: ignore[list-item]
    )
    queue.enqueue(job_type="write_flow", task_id=101, source="ai_source", source_item_id="f-1", payload={"priority_lane": "equity_fast"})
    queue.enqueue(job_type="write_flow", task_id=102, source="ai_source", source_item_id="f-2", payload={"priority_lane": "equity_fast"})

    # Drive worker 0 (fails) then worker 1 (succeeds) deterministically
    assert service._run_fast_worker_once(0, service.fast_processors[0]) is True
    assert fail_done.is_set()
    assert service._run_fast_worker_once(1, service.fast_processors[1]) is True
    assert ok_done.is_set()

    health = service.health()
    # Worker 1 succeeding must NOT clear worker 0's error
    assert health["fast_worker_errors"] == ["fast-0 boom", None]
    assert health["last_fast_worker_error"] == "fast-0 boom"
    assert health["queue_by_lane"] == {"equity_fast": {"failed": 1}}

    failed_hbs = [hb for hb in heartbeats if hb["success"] is False and hb["metadata"].get("lane") == "equity_fast"]
    ok_hbs = [hb for hb in heartbeats if hb["success"] is True and hb["metadata"].get("lane") == "equity_fast"]
    assert len(failed_hbs) == 1
    assert failed_hbs[0]["error"] == "fast-0 boom"
    assert failed_hbs[0]["metadata"]["fast_worker_idx"] == 0
    assert len(ok_hbs) == 1
    assert ok_hbs[0]["metadata"]["fast_worker_idx"] == 1


def test_search_stage_lock_serializes_concurrent_search_across_lanes() -> None:
    from packages.local_pipeline.processor import LocalPipelineProcessor
    from packages.local_pipeline.queue import LocalPipelineJob

    search_lock = threading.Lock()
    active_search = 0
    max_concurrent_search = 0
    active_write = 0
    max_concurrent_write = 0
    state_lock = threading.Lock()
    both_in_write = threading.Barrier(2, timeout=3)

    class _FakeRepo:
        def __init__(self) -> None:
            self.statuses = {1: "pending", 2: "pending"}

        def ensure_pipeline(self, task_id: int) -> None:
            return None

        def get_task(self, task_id: int):
            return type(
                "Task",
                (),
                {
                    "id": task_id,
                    "source": "ai_source",
                    "status": self.statuses[task_id],
                    "metadata": {"equity_jury_direct_publish": True},
                },
            )()

        def claim_task_by_id(self, stage: str, *, task_id: int, worker_id: str):
            return self.get_task(task_id)

    repo = _FakeRepo()

    class _FakeStageWorker:
        def __init__(self, stage: str, worker_id: str) -> None:
            self.stage = stage
            self.worker_id = worker_id

        def _resolve_task_author_name(self, task):
            return task

        def _expire_task_if_stale(self, task) -> bool:
            return False

        def process_claimed_task(self, task):
            nonlocal active_search, max_concurrent_search, active_write, max_concurrent_write
            if self.stage == "search":
                with state_lock:
                    active_search += 1
                    max_concurrent_search = max(max_concurrent_search, active_search)
                time.sleep(0.08)
                with state_lock:
                    active_search -= 1
                repo.statuses[task.id] = "deduped"
            elif self.stage == "write":
                with state_lock:
                    active_write += 1
                    max_concurrent_write = max(max_concurrent_write, active_write)
                both_in_write.wait()
                with state_lock:
                    active_write -= 1
                repo.statuses[task.id] = "auto_published"
            return type("StageRes", (), {"failed": False, "message": "ok"})()

    def make_processor(worker_id: str) -> LocalPipelineProcessor:
        proc = object.__new__(LocalPipelineProcessor)
        proc.x_repository = repo  # type: ignore[assignment]
        proc.worker_id = worker_id
        proc._search_stage_lock = search_lock
        proc._x_workers = {
            stage: _FakeStageWorker(stage, f"{worker_id}-{stage}")
            for stage in ("judge_crypto", "search", "write", "format_publish", "publish")
        }  # type: ignore[assignment]
        return proc

    p0 = make_processor("fast-0")
    p1 = make_processor("fast-1")
    job1 = LocalPipelineJob(1, "write_flow", 1, "ai_source", "s1", "running", 1, {"priority_lane": "equity_fast"}, "e")
    job2 = LocalPipelineJob(2, "write_flow", 2, "ai_source", "s2", "running", 1, {"priority_lane": "equity_fast"}, "e")

    errors: list[Exception] = []

    def run(proc, job):
        try:
            proc.process(job)
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    t1 = threading.Thread(target=run, args=(p0, job1))
    t2 = threading.Thread(target=run, args=(p1, job2))
    t1.start()
    t2.start()
    t1.join(5)
    t2.join(5)

    assert not errors
    assert max_concurrent_search == 1
    assert max_concurrent_write == 2


