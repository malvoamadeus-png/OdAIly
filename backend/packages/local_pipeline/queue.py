from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Sequence

from packages.common.storage import load_storage_settings

from .client import EQUITY_FAST_LANE


LocalPipelineJobType = Literal["write_flow", "alert_only"]


def utc_now() -> datetime:
    return datetime.now(UTC)


def encode_dt(value: datetime | None = None) -> str:
    return (value or utc_now()).isoformat()


def decode_payload(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        payload = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


@dataclass(frozen=True, slots=True)
class LocalPipelineJob:
    id: int
    job_type: LocalPipelineJobType
    task_id: int
    source: str
    source_item_id: str
    status: str
    attempt_count: int
    payload: dict[str, Any]
    storage_epoch: str
    lease_token: str | None = None


class LocalPipelineQueue:
    def __init__(self, path: Path, *, storage_epoch: str | None = None, max_attempts: int = 3) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self.path = path
        self.storage_epoch = storage_epoch or load_storage_settings().epoch
        self.max_attempts = max_attempts
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        from packages.common.storage import MonitoredPersistentSQLiteConnection
        conn = sqlite3.connect(self.path, timeout=30, factory=MonitoredPersistentSQLiteConnection)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS local_pipeline_jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_type TEXT NOT NULL CHECK (job_type IN ('write_flow', 'alert_only')),
                    task_id INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    source_item_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    payload TEXT NOT NULL DEFAULT '{}',
                    storage_epoch TEXT NOT NULL DEFAULT 'postgres-legacy',
                    locked_by TEXT,
                    locked_at TEXT,
                    lease_token TEXT,
                    next_attempt_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    last_error TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(source, source_item_id)
                )
                """
            )
            columns = {str(row["name"]) for row in conn.execute("PRAGMA table_info(local_pipeline_jobs)")}
            if "storage_epoch" not in columns:
                conn.execute(
                    "ALTER TABLE local_pipeline_jobs ADD COLUMN storage_epoch TEXT NOT NULL DEFAULT 'postgres-legacy'"
                )
            if "lease_token" not in columns:
                conn.execute("ALTER TABLE local_pipeline_jobs ADD COLUMN lease_token TEXT")
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_local_pipeline_jobs_epoch_status_next
                ON local_pipeline_jobs(storage_epoch, status, next_attempt_at, created_at)
                """
            )

    def enqueue(
        self,
        *,
        job_type: LocalPipelineJobType,
        task_id: int,
        source: str,
        source_item_id: str,
        payload: dict[str, Any] | None = None,
    ) -> LocalPipelineJob:
        encoded_payload = json.dumps(payload or {}, ensure_ascii=False, sort_keys=True)
        now = encode_dt()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO local_pipeline_jobs (
                    job_type, task_id, source, source_item_id, payload, storage_epoch,
                    status, next_attempt_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                ON CONFLICT(source, source_item_id) DO UPDATE SET
                    job_type = excluded.job_type,
                    task_id = excluded.task_id,
                    payload = excluded.payload,
                    status = CASE
                        WHEN local_pipeline_jobs.status = 'succeeded' THEN local_pipeline_jobs.status
                        ELSE 'pending'
                    END,
                    next_attempt_at = CASE
                        WHEN local_pipeline_jobs.status = 'succeeded' THEN local_pipeline_jobs.next_attempt_at
                        ELSE excluded.next_attempt_at
                    END,
                    updated_at = excluded.updated_at
                WHERE local_pipeline_jobs.storage_epoch = excluded.storage_epoch
                """,
                (job_type, task_id, source, source_item_id, encoded_payload, self.storage_epoch, now, now),
            )
            row = conn.execute(
                """
                SELECT *
                FROM local_pipeline_jobs
                WHERE source = ? AND source_item_id = ?
                """,
                (source, source_item_id),
            ).fetchone()
            return self._row_to_job(row)

    def claim_next(
        self,
        *,
        worker_id: str,
        lane: str | None = None,
        exclude_lanes: tuple[str, ...] = (),
    ) -> LocalPipelineJob | None:
        now = encode_dt()
        lease_token = uuid.uuid4().hex
        clauses = [
            "status IN ('pending', 'failed')",
            "attempt_count < ?",
            "storage_epoch = ?",
            "next_attempt_at <= ?",
        ]
        params: list[Any] = [self.max_attempts, self.storage_epoch, now]
        if lane is not None:
            clauses.append("COALESCE(json_extract(payload, '$.priority_lane'), '') = ?")
            params.append(lane)
        elif exclude_lanes:
            placeholders = ",".join("?" for _ in exclude_lanes)
            clauses.append(f"COALESCE(json_extract(payload, '$.priority_lane'), '') NOT IN ({placeholders})")
            params.extend(exclude_lanes)
        where_sql = " AND ".join(clauses)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                f"""
                SELECT *
                FROM local_pipeline_jobs
                WHERE {where_sql}
                ORDER BY created_at ASC, id ASC
                LIMIT 1
                """,
                tuple(params),
            ).fetchone()
            if row is None:
                conn.commit()
                return None
            conn.execute(
                """
                UPDATE local_pipeline_jobs
                SET status = 'running',
                    attempt_count = attempt_count + 1,
                    locked_by = ?,
                    locked_at = ?,
                    lease_token = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (worker_id, now, lease_token, now, int(row["id"])),
            )
            row = conn.execute("SELECT * FROM local_pipeline_jobs WHERE id = ?", (int(row["id"]),)).fetchone()
            conn.commit()
            return self._row_to_job(row)

    def requeue_stale_running_jobs(
        self,
        *,
        stale_before: datetime,
        exclude_worker_id: str | None = None,
        exclude_worker_ids: Sequence[str] | None = None,
    ) -> int:
        now = encode_dt()
        cutoff = encode_dt(stale_before)
        excluded = tuple(
            dict.fromkeys(
                worker_id
                for worker_id in (*(exclude_worker_ids or ()), exclude_worker_id)
                if worker_id
            )
        )
        where_clauses = [
            "status = 'running'",
            "storage_epoch = ?",
            "locked_at IS NOT NULL",
            "locked_at < ?",
        ]
        params: list[Any] = [self.max_attempts, now, now, self.storage_epoch, cutoff]
        if excluded:
            placeholders = ",".join("?" for _ in excluded)
            where_clauses.append(f"(locked_by IS NULL OR locked_by NOT IN ({placeholders}))")
            params.extend(excluded)
        where_sql = "\n                  AND ".join(where_clauses)
        with self._connect() as conn:
            cursor = conn.execute(
                f"""
                UPDATE local_pipeline_jobs
                SET status = CASE WHEN attempt_count >= ? THEN 'exhausted' ELSE 'failed' END,
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_token = NULL,
                    last_error = CASE
                        WHEN coalesce(last_error, '') = '' THEN 'stale running job requeued after worker restart'
                        ELSE substr(last_error, 1, 1800) || '\n[stale running job requeued after worker restart]'
                    END,
                    next_attempt_at = ?,
                    updated_at = ?
                WHERE {where_sql}
                """,
                tuple(params),
            )
            return int(cursor.rowcount or 0)

    def mark_succeeded(self, job_id: int, *, lease_token: str | None = None) -> bool:
        now = encode_dt()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE local_pipeline_jobs
                SET status = 'succeeded',
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_token = NULL,
                    last_error = NULL,
                    updated_at = ?
                WHERE id = ? AND (? IS NULL OR lease_token = ?)
                """,
                (now, job_id, lease_token, lease_token),
            )
            return bool(conn.execute("SELECT changes()").fetchone()[0])

    def mark_failed(self, job_id: int, *, error: str, attempt_count: int, lease_token: str | None = None) -> bool:
        delay = min(300, max(5, 2 ** min(attempt_count, 8)))
        next_attempt_at = encode_dt(utc_now() + timedelta(seconds=delay))
        now = encode_dt()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE local_pipeline_jobs
                SET status = CASE WHEN ? >= ? THEN 'exhausted' ELSE 'failed' END,
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_token = NULL,
                    last_error = ?,
                    next_attempt_at = CASE WHEN ? >= ? THEN ? ELSE ? END,
                    updated_at = ?
                WHERE id = ? AND (? IS NULL OR lease_token = ?)
                """,
                (
                    attempt_count,
                    self.max_attempts,
                    error[:2000],
                    attempt_count,
                    self.max_attempts,
                    now,
                    next_attempt_at,
                    now,
                    job_id,
                    lease_token,
                    lease_token,
                ),
            )
            return bool(conn.execute("SELECT changes()").fetchone()[0])

    def list_over_limit_jobs(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, job_type, task_id, source, source_item_id, status,
                       attempt_count, last_error, updated_at
                FROM local_pipeline_jobs
                WHERE storage_epoch = ?
                  AND status IN ('failed', 'running')
                  AND attempt_count >= ?
                ORDER BY updated_at ASC, id ASC
                """,
                (self.storage_epoch, self.max_attempts),
            ).fetchall()
        return [dict(row) for row in rows]

    def exhaust_over_limit_jobs(self) -> int:
        now = encode_dt()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE local_pipeline_jobs
                SET status = 'exhausted',
                    locked_by = NULL,
                    locked_at = NULL,
                    next_attempt_at = ?,
                    updated_at = ?
                WHERE storage_epoch = ?
                  AND status IN ('failed', 'running')
                  AND attempt_count >= ?
                """,
                (now, now, self.storage_epoch, self.max_attempts),
            )
            return int(cursor.rowcount or 0)

    def list_exhausted_jobs(self, *, limit: int = 5) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, job_type, task_id, source, source_item_id,
                       attempt_count, last_error, updated_at
                FROM local_pipeline_jobs
                WHERE storage_epoch = ? AND status = 'exhausted'
                ORDER BY updated_at DESC, id DESC
                LIMIT ?
                """,
                (self.storage_epoch, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def stats(self) -> dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT status, count(*) AS count
                FROM local_pipeline_jobs
                WHERE storage_epoch = ?
                GROUP BY status
                """,
                (self.storage_epoch,),
            ).fetchall()
        return {str(row["status"]): int(row["count"]) for row in rows}

    def stats_by_lane(self) -> dict[str, dict[str, int]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT COALESCE(NULLIF(json_extract(payload, '$.priority_lane'), ''), 'default') AS lane,
                       status,
                       count(*) AS count
                FROM local_pipeline_jobs
                WHERE storage_epoch = ?
                  AND status IN ('pending', 'running', 'failed')
                  AND attempt_count < ?
                GROUP BY lane, status
                ORDER BY lane, status
                """,
                (self.storage_epoch, self.max_attempts),
            ).fetchall()
        result: dict[str, dict[str, int]] = {}
        for row in rows:
            result.setdefault(str(row["lane"]), {})[str(row["status"])] = int(row["count"])
        return result

    def stats_by_epoch(self) -> dict[str, dict[str, int]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT storage_epoch, status, count(*) AS count
                FROM local_pipeline_jobs
                GROUP BY storage_epoch, status
                ORDER BY storage_epoch, status
                """
            ).fetchall()
        result: dict[str, dict[str, int]] = {}
        for row in rows:
            result.setdefault(str(row["storage_epoch"]), {})[str(row["status"])] = int(row["count"])
        return result

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> LocalPipelineJob:
        return LocalPipelineJob(
            id=int(row["id"]),
            job_type=str(row["job_type"]),  # type: ignore[arg-type]
            task_id=int(row["task_id"]),
            source=str(row["source"]),
            source_item_id=str(row["source_item_id"]),
            status=str(row["status"]),
            attempt_count=int(row["attempt_count"]),
            payload=decode_payload(row["payload"]),
            storage_epoch=str(row["storage_epoch"]),
            lease_token=row["lease_token"] if "lease_token" in row.keys() else None,
        )
