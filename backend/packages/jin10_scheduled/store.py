from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

from psycopg.types.json import Jsonb

from packages.common.pg_native import PostgresMigration, apply_schema_migrations, connect_postgres
from packages.jin10_monitor.models import JIN10_SOURCE, Jin10Item

from .timing import FINAL_REVIEW_GRACE, IDLE_LIMIT, LEAD_TIME, PHASE_DURATION, poll_interval, stop_at


SCHEMA = "jin10_scheduled"
SCHEMA_SQL = """
CREATE TABLE events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    topic text NOT NULL,
    scheduled_at timestamptz NOT NULL,
    tracking_start_at timestamptz NOT NULL,
    anchor_at timestamptz NOT NULL,
    next_poll_at timestamptz NOT NULL,
    allow_auto_publish boolean NOT NULL DEFAULT false,
    created_by text NOT NULL,
    last_match_at timestamptz,
    last_poll_at timestamptz,
    last_poll_error text,
    extended_until timestamptz,
    finished_at timestamptz,
    stop_reason text
);
CREATE INDEX events_active ON events (tracking_start_at) WHERE stop_reason IS NULL;

CREATE TABLE items (
    event_id bigint NOT NULL REFERENCES events(id),
    source_item_id text NOT NULL,
    title text NOT NULL,
    content text NOT NULL,
    source_url text,
    source_at timestamptz NOT NULL,
    raw_payload jsonb NOT NULL,
    observed_at timestamptz NOT NULL,
    decision text,
    reason text,
    task_id bigint,
    enqueued boolean NOT NULL DEFAULT false,
    attempts int NOT NULL DEFAULT 0,
    retry_at timestamptz,
    error text,
    PRIMARY KEY (event_id, source_item_id)
);
CREATE INDEX items_unjudged ON items (observed_at) WHERE decision IS NULL;
CREATE INDEX items_outbox ON items (observed_at) WHERE task_id IS NOT NULL AND NOT enqueued;
"""
CHECKSUM = hashlib.sha256(SCHEMA_SQL.encode()).hexdigest()


def _connect():
    return connect_postgres(schema=SCHEMA)


class ScheduledJin10Store:
    def initialize(self) -> None:
        with _connect() as conn:
            apply_schema_migrations(
                conn,
                schema=SCHEMA,
                component=SCHEMA,
                migrations=(PostgresMigration(1, "scheduled Jin10 events", CHECKSUM, lambda db: db.execute(SCHEMA_SQL)),),
            )

    def create(self, *, topic: str, scheduled_at: datetime, allow_auto_publish: bool, actor: str) -> int:
        starts_at = scheduled_at - LEAD_TIME
        with _connect() as conn:
            row = conn.execute(
                """
                INSERT INTO events (topic, scheduled_at, tracking_start_at, anchor_at, next_poll_at,
                                    allow_auto_publish, created_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (topic, scheduled_at, starts_at, starts_at, starts_at, allow_auto_publish, actor),
            ).fetchone()
        return row["id"]

    def stop(self, event_id: int, now: datetime) -> bool:
        with _connect() as conn, conn.transaction():
            changed = conn.execute(
                """
                UPDATE events SET finished_at=%s, stop_reason='manual'
                WHERE id=%s AND stop_reason IS NULL
                """,
                (now, event_id),
            ).rowcount
            if changed:
                conn.execute(
                    "UPDATE items SET decision='cancelled' WHERE event_id=%s AND decision IS NULL",
                    (event_id,),
                )
        return bool(changed)

    def extend(self, event_id: int, now: datetime) -> bool:
        with _connect() as conn, conn.transaction():
            event = conn.execute("SELECT * FROM events WHERE id=%s FOR UPDATE", (event_id,)).fetchone()
            if not event or now < event["tracking_start_at"]:
                return False
            if event["stop_reason"] or now >= stop_at(event):
                conn.execute(
                    """
                    UPDATE events SET anchor_at=%s, tracking_start_at=%s, next_poll_at=%s,
                        finished_at=NULL, stop_reason=NULL, extended_until=NULL, last_poll_error=NULL
                    WHERE id=%s
                    """,
                    (now, now, now, event_id),
                )
            else:
                conn.execute(
                    "UPDATE events SET extended_until=%s WHERE id=%s",
                    (stop_at(event) + IDLE_LIMIT, event_id),
                )
        return True

    def due(self, now: datetime) -> list[dict]:
        with _connect() as conn, conn.transaction():
            active = conn.execute(
                """
                SELECT e.*, progress.latest_hit
                FROM events e
                LEFT JOIN LATERAL (
                    SELECT max(p.search_completed_at) AS latest_hit
                    FROM items i
                    JOIN main.x_task_pipeline p ON p.task_id=i.task_id
                    WHERE i.event_id=e.id AND p.search_result->>'is_duplicate'='false'
                ) progress ON true
                WHERE stop_reason IS NULL AND tracking_start_at<=%s
                ORDER BY tracking_start_at, id
                FOR UPDATE OF e
                """,
                (now,),
            ).fetchall()
            due = []
            for event in active:
                hit = event["latest_hit"]
                if hit and (event["last_match_at"] is None or hit > event["last_match_at"]):
                    event["last_match_at"] = hit
                    event["next_poll_at"] = min(event["next_poll_at"], hit + timedelta(seconds=10))
                    conn.execute(
                        "UPDATE events SET last_match_at=%s, next_poll_at=%s WHERE id=%s",
                        (hit, event["next_poll_at"], event["id"]),
                    )
                deadline = stop_at(event)
                if now >= deadline:
                    self._finish_if_quiet(conn, event, now, deadline)
                elif now >= event["next_poll_at"]:
                    due.append(event)
            return due

    @staticmethod
    def _finish_if_quiet(conn, event: dict, now: datetime, deadline: datetime) -> None:
        pending = conn.execute(
            """
            SELECT
                count(*) FILTER (WHERE i.decision IS NULL OR (i.task_id IS NOT NULL
                    AND (NOT i.enqueued OR t.status IN ('judged','deduping')))) AS waiting,
                count(*) FILTER (WHERE (i.decision='failed' OR t.status='search_failed')
                    AND i.observed_at>=%s) AS failed
            FROM items i LEFT JOIN main.tasks t ON t.id=i.task_id
            WHERE i.event_id=%s
            """,
            (max(event["anchor_at"], event["last_match_at"] or event["anchor_at"]), event["id"]),
        ).fetchone()
        if pending["waiting"] and now < deadline + FINAL_REVIEW_GRACE:
            return
        reason = "quiet"
        if event["last_poll_error"] or event["last_poll_at"] is None:
            reason = "fetch_error"
        elif pending["waiting"] or pending["failed"]:
            reason = "review_error"
        conn.execute(
            "UPDATE events SET stop_reason=%s, finished_at=%s WHERE id=%s",
            (reason, now, event["id"]),
        )
        conn.execute(
            "UPDATE items SET decision='cancelled' WHERE event_id=%s AND decision IS NULL",
            (event["id"],),
        )

    def record_poll(
        self, event: dict, *, at: datetime, items: list[Jin10Item], error: str | None = None
    ) -> None:
        anchor = max(event["anchor_at"], event["last_match_at"] or event["anchor_at"])
        interval = poll_interval(at, anchor)
        next_at = at + timedelta(seconds=interval)
        for boundary in (anchor + PHASE_DURATION, anchor + 2 * PHASE_DURATION, stop_at(event)):
            if at < boundary < next_at:
                next_at = boundary
        with _connect() as conn, conn.transaction():
            changed = conn.execute(
                """
                UPDATE events SET last_poll_at=%s, last_poll_error=%s, next_poll_at=%s
                WHERE id=%s AND stop_reason IS NULL AND tracking_start_at=%s
                """,
                (at, error, next_at, event["id"], event["tracking_start_at"]),
            ).rowcount
            if not changed:
                return
            rows = [
                (event["id"], item.source_item_id, item.title, item.content, item.source_url,
                 item.published_at, Jsonb(item.raw_payload), at)
                for item in items
                if item.published_at is not None and event["tracking_start_at"] <= item.published_at
            ]
            if rows:
                with conn.cursor() as cursor:
                    cursor.executemany(
                        """
                        INSERT INTO items (event_id,source_item_id,title,content,source_url,
                                           source_at,raw_payload,observed_at)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT (event_id,source_item_id) DO NOTHING
                        """,
                        rows,
                    )

    def review_batch(self, now: datetime) -> tuple[list[dict], list[dict]]:
        with _connect() as conn:
            event = conn.execute(
                """
                SELECT i.event_id FROM items i JOIN events e ON e.id=i.event_id
                WHERE i.decision IS NULL AND e.stop_reason IS NULL
                  AND (i.retry_at IS NULL OR i.retry_at<=%s)
                ORDER BY i.observed_at, i.source_at, i.event_id LIMIT 1
                """,
                (now,),
            ).fetchone()
            if not event:
                return [], []
            rows = conn.execute(
                """
                SELECT i.*, e.topic, e.scheduled_at
                FROM items i JOIN events e ON i.event_id=e.id
                WHERE i.event_id=%s AND i.decision IS NULL AND e.stop_reason IS NULL
                  AND (i.retry_at IS NULL OR i.retry_at<=%s)
                ORDER BY i.source_at, i.source_item_id LIMIT 10
                """,
                (event["event_id"], now),
            ).fetchall()
            context = conn.execute(
                """
                SELECT title,content,source_at FROM items WHERE event_id=%s AND decision='match'
                ORDER BY source_at DESC LIMIT 5
                """,
                (event["event_id"],),
            ).fetchall()
            return rows, context

    def record_review_error(self, rows: list[dict], error: str, now: datetime) -> None:
        with _connect() as conn, conn.cursor() as cursor:
            cursor.executemany(
                """
                UPDATE items SET error=%s, attempts=attempts+1, retry_at=%s,
                    decision=CASE WHEN attempts>=2 THEN 'failed' ELSE NULL END
                WHERE event_id=%s AND source_item_id=%s AND decision IS NULL
                """,
                [(error[:1000], now + timedelta(seconds=10), r["event_id"], r["source_item_id"]) for r in rows],
            )

    def record_review(self, row: dict, *, matches: bool, reason: str) -> None:
        with _connect() as conn, conn.transaction():
            event = conn.execute(
                "SELECT * FROM events WHERE id=%s AND stop_reason IS NULL FOR UPDATE",
                (row["event_id"],),
            ).fetchone()
            if not event:
                return
            task_id = None
            decision = "irrelevant"
            if matches:
                task = self._insert_task(conn, row, event, reason)
                task_id = task["id"] if task else None
                decision = "match" if task else "duplicate_source"
            conn.execute(
                """
                UPDATE items SET decision=%s, reason=%s, task_id=%s, error=NULL
                WHERE event_id=%s AND source_item_id=%s AND decision IS NULL
                """,
                (decision, reason, task_id, row["event_id"], row["source_item_id"]),
            )

    @staticmethod
    def _insert_task(conn, row: dict, event: dict, reason: str) -> dict | None:
        metadata = {
            "source_kind": JIN10_SOURCE,
            "jin10_scheduled_event_id": event["id"],
            "jin10_scheduled_allow_auto_publish": event["allow_auto_publish"],
        }
        task = conn.execute(
            """
            INSERT INTO main.tasks (source, source_item_id, source_url, title, content,
                                    published_at, raw_payload, metadata, status)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'judged')
            ON CONFLICT (source,source_item_id) DO NOTHING
            RETURNING id
            """,
            (JIN10_SOURCE, row["source_item_id"], row["source_url"], row["title"], row["content"],
             row["source_at"], Jsonb(row["raw_payload"]), Jsonb(metadata)),
        ).fetchone()
        if task:
            conn.execute(
                """
                INSERT INTO main.x_task_pipeline (task_id,news_type,judge_output,judge_completed_at)
                VALUES (%s,'regular',%s,now())
                """,
                (task["id"], Jsonb({"reason": reason, "topic": event["topic"], "route": "regular"})),
            )
        return task

    def outbox(self, now: datetime) -> list[dict]:
        with _connect() as conn:
            return conn.execute(
                """
                SELECT event_id, source_item_id, task_id FROM items
                WHERE task_id IS NOT NULL AND NOT enqueued AND (retry_at IS NULL OR retry_at<=%s)
                ORDER BY observed_at LIMIT 10
                """,
                (now,),
            ).fetchall()

    def record_enqueue(self, row: dict, now: datetime, error: str | None) -> None:
        with _connect() as conn:
            conn.execute(
                """
                UPDATE items SET enqueued=%s, error=%s, retry_at=%s WHERE event_id=%s AND source_item_id=%s
                """,
                (error is None, error, now + timedelta(seconds=10) if error else None,
                 row["event_id"], row["source_item_id"]),
            )

    def dashboard(self, now: datetime) -> dict[str, Any]:
        with _connect() as conn:
            events = conn.execute(
                """
                SELECT * FROM events ORDER BY (stop_reason IS NULL) DESC,
                    CASE WHEN stop_reason IS NULL THEN scheduled_at END,
                    scheduled_at DESC LIMIT 100
                """,
            ).fetchall()
            matches = conn.execute(
                """
                SELECT i.event_id,i.source_item_id,i.title,i.source_url,i.source_at,i.decision,i.reason,i.task_id,t.status,i.error
                FROM items i LEFT JOIN main.tasks t ON t.id=i.task_id
                WHERE i.event_id=ANY(%s) AND i.decision IN ('match','duplicate_source','failed')
                ORDER BY i.observed_at DESC LIMIT 50
                """,
                ([e["id"] for e in events],),
            ).fetchall()
        for event in events:
            anchor = max(event["anchor_at"], event["last_match_at"] or event["anchor_at"])
            deadline = stop_at(event)
            active = event["stop_reason"] is None and event["tracking_start_at"] <= now < deadline
            event["poll_interval_seconds"] = poll_interval(now, anchor) if active else None
            event["expected_stop_at"] = deadline if event["stop_reason"] is None else None
        return {
            "events": [_encode_dates(e) for e in events],
            "matches": [_encode_dates(m) for m in matches],
        }


def _encode_dates(row: dict) -> dict:
    return {key: value.astimezone(UTC).isoformat() if isinstance(value, datetime) else value
            for key, value in row.items()}
