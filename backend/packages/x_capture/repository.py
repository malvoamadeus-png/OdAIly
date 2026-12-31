from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from hashlib import sha256
from contextlib import contextmanager
from typing import Any, Protocol

from packages.common.attempt_sampling import (
    NOOP_SUCCESS_WINDOW,
    should_sample_x_capture_attempt,
    x_capture_attempt_fingerprint,
)
from packages.common.pipeline_schema import CONSOLE_AUTH_SCHEMA_SQL, PIPELINE_MONITORING_SCHEMA_SQL
from packages.common.pg_native import PostgresMigration, apply_schema_migrations, connect_postgres, postgres_transaction
from packages.common.storage import load_storage_settings
from packages.system_observability.postgres_schema import ensure_source_state_schema

from .client import normalize_username
from .models import CaptureRecord, CaptureRunStats, XCaptureAccount, XCaptureSettings
from .naming import choose_effective_author_name, normalize_lookup_username, normalize_write_name


CONFIG_NOTIFY_CHANNEL = "x_capture_config_changed"
X_CAPTURE_MAX_CONCURRENCY = 128

WIDEN_MAX_CONCURRENCY_SQL = """
ALTER TABLE x_capture_settings DROP CONSTRAINT IF EXISTS x_capture_settings_max_concurrency_check;
ALTER TABLE x_capture_settings ADD CONSTRAINT x_capture_settings_max_concurrency_check CHECK (max_concurrency BETWEEN 1 AND 128);
"""

X_CAPTURE_SOURCE_TRIGGER_SQL = """CREATE TRIGGER trg_odaily_x_capture_attempts
AFTER INSERT OR UPDATE ON main.x_capture_attempts FOR EACH ROW
EXECUTE FUNCTION main.odaily_capture_source_state('1','id','username_lower','status','source',
'candidate_count','seeded_count','new_count','saved_count','error','started_at','finished_at')"""


def _install_capture_attempt_trigger(connection) -> None:
    ensure_source_state_schema(connection)
    connection.execute(X_CAPTURE_SOURCE_TRIGGER_SQL)


def _attempt_fingerprint(stats: CaptureRunStats) -> tuple[dict[str, Any], str]:
    metadata = dict(stats.metadata)
    fingerprint = x_capture_attempt_fingerprint(
        status=stats.status,
        candidate_count=stats.candidate_count,
        seeded_count=stats.seeded_count,
        new_count=stats.new_count,
        saved_count=stats.saved_count,
        error=stats.error,
        metadata=metadata,
    )
    return metadata, fingerprint


def evaluate_attempt_sample(
    stats: CaptureRunStats,
    *,
    finished_at: datetime,
    working_cache: dict[int, tuple[datetime, str]],
    pending_cache_updates: dict[int, tuple[datetime, str]],
    fetch_previous: Callable[[int, datetime], tuple[datetime | None, str | None]],
) -> tuple[bool, dict[str, Any]]:
    metadata, fingerprint = _attempt_fingerprint(stats)
    is_noop_success = stats.status == "success" and stats.new_count == 0 and stats.saved_count == 0
    if not is_noop_success:
        return True, metadata
    cached = working_cache.get(stats.account.id)
    if cached is not None and not should_sample_x_capture_attempt(
        status=stats.status,
        new_count=stats.new_count,
        saved_count=stats.saved_count,
        fingerprint=fingerprint,
        finished_at=finished_at,
        previous_finished_at=cached[0],
        previous_fingerprint=cached[1],
    ):
        return False, metadata
    previous_finished_at, previous_fingerprint = fetch_previous(stats.account.id, finished_at - NOOP_SUCCESS_WINDOW)
    should_insert = should_sample_x_capture_attempt(
        status=stats.status,
        new_count=stats.new_count,
        saved_count=stats.saved_count,
        fingerprint=fingerprint,
        finished_at=finished_at,
        previous_finished_at=previous_finished_at,
        previous_fingerprint=previous_fingerprint,
    )
    if should_insert:
        working_cache[stats.account.id] = (finished_at, fingerprint)
        pending_cache_updates[stats.account.id] = (finished_at, fingerprint)
    elif previous_finished_at is not None and previous_fingerprint is not None:
        working_cache[stats.account.id] = (previous_finished_at, previous_fingerprint)
        pending_cache_updates[stats.account.id] = (previous_finished_at, previous_fingerprint)
    return should_insert, metadata


class XCaptureRepository(Protocol):
    def get_settings(self) -> XCaptureSettings: ...
    def update_settings(
        self,
        *,
        global_interval_seconds: int | None = None,
        max_concurrency: int | None = None,
        jitter_seconds: int | None = None,
    ) -> XCaptureSettings: ...
    def list_accounts(self, *, include_disabled: bool = False) -> list[XCaptureAccount]: ...
    def create_account(
        self,
        *,
        username_or_url: str,
        display_name: str | None = None,
        write_name: str | None = None,
        interval_seconds: int | None = None,
        enabled: bool = True,
        is_ai_source: bool = False,
    ) -> XCaptureAccount: ...
    def update_account(
        self,
        account_id: int,
        *,
        display_name: str | None | _Unset = None,
        write_name: str | None | _Unset = None,
        interval_seconds: int | None | _Unset = None,
        enabled: bool | None = None,
        is_ai_source: bool | None = None,
    ) -> XCaptureAccount: ...
    def get_account_by_username(self, username_or_url: str) -> XCaptureAccount | None: ...
    def resolve_effective_author_name(
        self,
        *,
        author_username: str | None,
        author_display_name: str | None,
    ) -> str | None: ...
    def delete_account(self, account_id: int) -> None: ...
    def mark_account_seeded(self, account: XCaptureAccount, tweet_ids: list[str]) -> None: ...
    def mark_seen(self, account: XCaptureAccount, tweet_id: str, *, seeded: bool) -> bool: ...
    def unseen_tweet_ids(self, tweet_ids: list[str]) -> set[str]: ...
    def save_task(self, account: XCaptureAccount, record: CaptureRecord) -> int | None: ...
    def record_attempt(self, stats: CaptureRunStats, *, started_at: datetime, finished_at: datetime) -> None: ...
    def prune_attempts_before(self, cutoff: datetime) -> int: ...
    def list_recent_attempts(self, *, limit: int = 25) -> list[dict[str, Any]]: ...
    def list_recent_tasks(self, *, limit: int = 25) -> list[dict[str, Any]]: ...
    def record_worker_heartbeat(
        self,
        *,
        component: str,
        worker_id: str,
        status: str,
        success: bool,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None: ...


class _Unset:
    pass


UNSET = _Unset()


def get_database_url() -> str:
    from packages.common.storage import load_postgres_settings

    return load_postgres_settings().dsn


def utc_now() -> datetime:
    return datetime.now(UTC)


def _import_psycopg():
    try:
        from psycopg.types.json import Jsonb
    except Exception as exc:  # pragma: no cover - exercised only when dependency is absent.
        raise RuntimeError("psycopg is required for PostgreSQL storage") from exc
    return None, None, Jsonb


def _row_to_settings(row: dict[str, Any]) -> XCaptureSettings:
    return XCaptureSettings(
        global_interval_seconds=int(row["global_interval_seconds"]),
        max_concurrency=int(row["max_concurrency"]),
        jitter_seconds=int(row["jitter_seconds"]),
        updated_at=row.get("updated_at"),
    )


def _row_to_account(row: dict[str, Any]) -> XCaptureAccount:
    return XCaptureAccount(
        id=int(row["id"]),
        username=str(row["username"]),
        username_lower=str(row["username_lower"]),
        display_name=row.get("display_name"),
        write_name=row.get("write_name"),
        profile_url=row.get("profile_url"),
        enabled=bool(row["enabled"]),
        is_ai_source=bool(row.get("is_ai_source", False)),
        interval_seconds=row.get("interval_seconds"),
        seeded_at=row.get("seeded_at"),
        last_polled_at=row.get("last_polled_at"),
        last_success_at=row.get("last_success_at"),
        last_error=row.get("last_error"),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
    )


class PostgresXCaptureRepository:
    def __init__(self, database_url: str | None = None) -> None:
        if database_url is not None:
            raise ValueError("Configure ODAILY_POSTGRES_DSN instead of passing a database URL")
        from psycopg.types.json import Jsonb

        self._Jsonb = Jsonb
        self.application_name = "odaily-x-capture"
        self._noop_cache_lock = threading.Lock()
        self._noop_sample_cache: dict[int, tuple[datetime, str]] = {}

    @contextmanager
    def _connect(self, *, autocommit: bool = False):
        if autocommit:
            raise ValueError("Repository operations use explicit transactions")
        with connect_postgres(schema="main", application_name=self.application_name) as conn:
            with postgres_transaction(conn):
                yield conn

    def init_schema(self) -> None:
        self.initialize_schema()

    @staticmethod
    def initialize_schema() -> None:
        with connect_postgres(schema="main", application_name="odaily-x-capture-migrate") as conn:
            apply_schema_migrations(
                conn,
                schema="main",
                component="x_capture",
                migrations=(PostgresMigration(
                    1, "x_capture_initial", sha256(SCHEMA_SQL.encode()).hexdigest(),
                    lambda connection: connection.execute(SCHEMA_SQL),
                ), PostgresMigration(
                    2, "x_capture_external_error_counter", sha256(b"ALTER TABLE x_capture_attempts ADD COLUMN IF NOT EXISTS odaily_external_error_counted integer NOT NULL DEFAULT 0").hexdigest(),
                    lambda connection: connection.execute("ALTER TABLE x_capture_attempts ADD COLUMN IF NOT EXISTS odaily_external_error_counted integer NOT NULL DEFAULT 0"),
                ), PostgresMigration(
                    3, "x_capture_information_projection", sha256(X_CAPTURE_SOURCE_TRIGGER_SQL.encode()).hexdigest(),
                    _install_capture_attempt_trigger,
                ), PostgresMigration(
                    4, "x_capture_widen_max_concurrency", sha256(WIDEN_MAX_CONCURRENCY_SQL.encode()).hexdigest(),
                    lambda connection: connection.execute(WIDEN_MAX_CONCURRENCY_SQL),
                )),
            )

    def notify_config_changed(self) -> None:
        with self._connect() as conn:
            conn.execute("SELECT pg_notify(%s, %s)", (CONFIG_NOTIFY_CHANNEL, "manual"))

    def get_settings(self) -> XCaptureSettings:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO x_capture_settings (singleton_key)
                VALUES ('global')
                ON CONFLICT (singleton_key) DO NOTHING
                RETURNING *
                """
            ).fetchone()
            if row is None:
                row = conn.execute("SELECT * FROM x_capture_settings WHERE singleton_key = 'global'").fetchone()
            return _row_to_settings(row)

    def update_settings(
        self,
        *,
        global_interval_seconds: int | None = None,
        max_concurrency: int | None = None,
        jitter_seconds: int | None = None,
    ) -> XCaptureSettings:
        current = self.get_settings()
        values = {
            "global_interval_seconds": global_interval_seconds or current.global_interval_seconds,
            "max_concurrency": max_concurrency or current.max_concurrency,
            "jitter_seconds": jitter_seconds if jitter_seconds is not None else current.jitter_seconds,
        }
        with self._connect() as conn:
            row = conn.execute(
                """
                UPDATE x_capture_settings
                SET global_interval_seconds = %(global_interval_seconds)s,
                    max_concurrency = %(max_concurrency)s,
                    jitter_seconds = %(jitter_seconds)s,
                    config_version = config_version + 1,
                    updated_at = now()
                WHERE singleton_key = 'global'
                RETURNING *
                """,
                values,
            ).fetchone()
            return _row_to_settings(row)

    def list_accounts(self, *, include_disabled: bool = False) -> list[XCaptureAccount]:
        where = "" if include_disabled else "WHERE enabled = true"
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT *
                FROM x_capture_accounts
                {where}
                ORDER BY enabled DESC, username_lower ASC
                """
            ).fetchall()
        return [_row_to_account(row) for row in rows]

    def create_account(
        self,
        *,
        username_or_url: str,
        display_name: str | None = None,
        write_name: str | None = None,
        interval_seconds: int | None = None,
        enabled: bool = True,
        is_ai_source: bool = False,
    ) -> XCaptureAccount:
        username = normalize_username(username_or_url)
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO x_capture_accounts (
                    username, username_lower, display_name, write_name, profile_url, enabled, is_ai_source, interval_seconds
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (username_lower) DO UPDATE
                SET username = EXCLUDED.username,
                    display_name = COALESCE(EXCLUDED.display_name, x_capture_accounts.display_name),
                    write_name = COALESCE(EXCLUDED.write_name, x_capture_accounts.write_name),
                    profile_url = EXCLUDED.profile_url,
                    enabled = EXCLUDED.enabled,
                    is_ai_source = EXCLUDED.is_ai_source,
                    interval_seconds = EXCLUDED.interval_seconds,
                    updated_at = now()
                RETURNING *
                """,
                (
                    username,
                    username.lower(),
                    display_name.strip() if display_name else None,
                    normalize_write_name(write_name),
                    f"https://x.com/{username}",
                    enabled,
                    is_ai_source,
                    interval_seconds,
                ),
            ).fetchone()
            return _row_to_account(row)

    def update_account(
        self,
        account_id: int,
        *,
        display_name: str | None | _Unset = UNSET,
        write_name: str | None | _Unset = UNSET,
        interval_seconds: int | None | _Unset = UNSET,
        enabled: bool | None = None,
        is_ai_source: bool | None = None,
    ) -> XCaptureAccount:
        fields: list[str] = ["updated_at = now()"]
        params: dict[str, Any] = {"id": account_id}
        if not isinstance(display_name, _Unset):
            fields.append("display_name = %(display_name)s")
            params["display_name"] = display_name.strip() if display_name else None
        if not isinstance(write_name, _Unset):
            fields.append("write_name = %(write_name)s")
            params["write_name"] = normalize_write_name(write_name)
        if not isinstance(interval_seconds, _Unset):
            fields.append("interval_seconds = %(interval_seconds)s")
            params["interval_seconds"] = interval_seconds
        if enabled is not None:
            fields.append("enabled = %(enabled)s")
            params["enabled"] = enabled
        if is_ai_source is not None:
            fields.append("is_ai_source = %(is_ai_source)s")
            params["is_ai_source"] = is_ai_source
        with self._connect() as conn:
            row = conn.execute(
                f"""
                UPDATE x_capture_accounts
                SET {", ".join(fields)}
                WHERE id = %(id)s
                RETURNING *
                """,
                params,
            ).fetchone()
            if row is None:
                raise ValueError(f"X capture account not found: {account_id}")
            return _row_to_account(row)

    def get_account_by_username(self, username_or_url: str) -> XCaptureAccount | None:
        username = normalize_lookup_username(username_or_url)
        if not username:
            return None
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT *
                FROM x_capture_accounts
                WHERE username_lower = %s
                LIMIT 1
                """,
                (username.lower(),),
            ).fetchone()
        return _row_to_account(row) if row else None

    def resolve_effective_author_name(
        self,
        *,
        author_username: str | None,
        author_display_name: str | None,
    ) -> str | None:
        account = self.get_account_by_username(author_username or "")
        return choose_effective_author_name(
            write_name=account.write_name if account else None,
            author_display_name=author_display_name,
            author_username=author_username,
        )

    def delete_account(self, account_id: int) -> None:
        with self._connect() as conn:
            row = conn.execute("DELETE FROM x_capture_accounts WHERE id = %s RETURNING id", (account_id,)).fetchone()
            if row is None:
                raise ValueError(f"X capture account not found: {account_id}")

    def mark_account_seeded(self, account: XCaptureAccount, tweet_ids: list[str]) -> None:
        with self._connect() as conn:
            for tweet_id in tweet_ids:
                conn.execute(
                    """
                    INSERT INTO x_seen_tweets (tweet_id, account_id, username_lower, seeded)
                    VALUES (%s, %s, %s, true)
                    ON CONFLICT (tweet_id) DO NOTHING
                    """,
                    (tweet_id, account.id, account.username_lower),
                )
            conn.execute("UPDATE x_capture_accounts SET seeded_at = now(), updated_at = now() WHERE id = %s", (account.id,))

    def mark_seen(self, account: XCaptureAccount, tweet_id: str, *, seeded: bool) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO x_seen_tweets (tweet_id, account_id, username_lower, seeded)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (tweet_id) DO NOTHING
                RETURNING tweet_id
                """,
                (tweet_id, account.id, account.username_lower, seeded),
            ).fetchone()
            return row is not None

    def unseen_tweet_ids(self, tweet_ids: list[str]) -> set[str]:
        if not tweet_ids:
            return set()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT tweet_id FROM x_seen_tweets WHERE tweet_id = ANY(%s)",
                (tweet_ids,),
            ).fetchall()
        seen = {str(row["tweet_id"]) for row in rows}
        return set(tweet_ids) - seen

    def list_recent_seen_tweet_ids(self, *, limit: int = 50_000) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT tweet_id FROM x_seen_tweets ORDER BY created_at DESC LIMIT %s",
                (max(1, int(limit)),),
            ).fetchall()
        return [str(row["tweet_id"]) for row in rows]

    def save_task(self, account: XCaptureAccount, record: CaptureRecord) -> int | None:
        effective_author_name = choose_effective_author_name(
            write_name=account.write_name,
            author_display_name=record.author_display_name,
            author_username=record.author_username,
        )
        metadata = {
            **record.metadata,
            "platform": record.platform,
            "account_id": account.id,
            "account_username": account.username,
            "author_username": record.author_username,
            "author_display_name": record.author_display_name,
            "effective_author_name": effective_author_name,
            "x_account_is_ai_source": account.is_ai_source,
            "created_at": record.created_at,
            "reply_count": record.reply_count,
            "retweet_count": record.retweet_count,
            "like_count": record.like_count,
            "bookmark_count": record.bookmark_count,
            "view_count": record.view_count,
            "media_urls": record.media_urls,
        }
        payload = {
            "platform": record.platform,
            "tweet_id": record.tweet_id,
            "url": record.url,
            "text": record.text,
            "metadata": metadata,
            "raw_payload": record.raw_payload,
        }
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO tasks (
                    source, source_item_id, source_url, title, content, published_at, raw_payload, metadata, status
                )
                VALUES ('x', %(tweet_id)s, %(url)s, %(title)s, %(content)s, %(published_at)s, %(raw_payload)s, %(metadata)s, 'pending')
                ON CONFLICT (source, source_item_id) DO UPDATE SET
                    updated_at = tasks.updated_at
                RETURNING id
                """,
                {
                    "tweet_id": record.tweet_id,
                    "url": record.url,
                    "title": f"@{record.author_username}: {record.text[:80]}",
                    "content": record.text,
                    "published_at": record.created_at,
                    "raw_payload": self._Jsonb(payload["raw_payload"]),
                    "metadata": self._Jsonb(payload["metadata"]),
                },
            ).fetchone()
            return int(row["id"]) if row is not None else None

    def record_attempt(self, stats: CaptureRunStats, *, started_at: datetime, finished_at: datetime) -> None:
        self.record_attempts_batch([(stats, started_at, finished_at)])

    def record_attempts_batch(self, items: Sequence[tuple[CaptureRunStats, datetime, datetime]]) -> None:
        if not items:
            return
        with self._noop_cache_lock:
            working_cache = dict(self._noop_sample_cache)
        pending_cache_updates: dict[int, tuple[datetime, str]] = {}
        account_updates: dict[int, dict[str, Any]] = {}
        with self._connect() as conn:
            def fetch_previous(account_id: int, cutoff: datetime) -> tuple[datetime | None, str | None]:
                previous = conn.execute(
                    """
                    SELECT finished_at, metadata
                    FROM x_capture_attempts
                    WHERE account_id = %s
                      AND status = 'success'
                      AND new_count = 0
                      AND saved_count = 0
                      AND finished_at >= %s
                    ORDER BY finished_at DESC, id DESC
                    LIMIT 1
                    """,
                    (account_id, cutoff),
                ).fetchone()
                if previous is None:
                    return None, None
                previous_metadata = previous.get("metadata") or {}
                return previous.get("finished_at"), x_capture_attempt_fingerprint(
                    status="success",
                    candidate_count=int(previous_metadata.get("candidate_count") or 0),
                    seeded_count=int(previous_metadata.get("seeded_count") or 0),
                    new_count=0,
                    saved_count=0,
                    error=None,
                    metadata=previous_metadata,
                )

            for stats, started_at, finished_at in items:
                should_insert, metadata = evaluate_attempt_sample(
                    stats,
                    finished_at=finished_at,
                    working_cache=working_cache,
                    pending_cache_updates=pending_cache_updates,
                    fetch_previous=fetch_previous,
                )
                if should_insert:
                    persisted_metadata = {
                        **metadata,
                        "candidate_count": stats.candidate_count,
                        "seeded_count": stats.seeded_count,
                    }
                    source_name = str(metadata.get("source") or "fxtwitter").strip() or "fxtwitter"
                    conn.execute(
                        """
                        INSERT INTO x_capture_attempts (
                            account_id, username_lower, status, source, candidate_count, seeded_count,
                            new_count, saved_count, error, started_at, finished_at, metadata
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            stats.account.id,
                            stats.account.username_lower,
                            stats.status,
                            source_name,
                            stats.candidate_count,
                            stats.seeded_count,
                            stats.new_count,
                            stats.saved_count,
                            stats.error,
                            started_at,
                            finished_at,
                            self._Jsonb(persisted_metadata),
                        ),
                    )
                account_updates[stats.account.id] = {
                    "finished_at": finished_at,
                    "status": stats.status,
                    "error": stats.error,
                    "account_id": stats.account.id,
                }
            for params in account_updates.values():
                conn.execute(
                    """
                    UPDATE x_capture_accounts
                    SET last_polled_at = %(finished_at)s,
                        last_success_at = CASE WHEN %(status)s = 'success' THEN %(finished_at)s ELSE last_success_at END,
                        last_error = CASE WHEN %(status)s = 'success' THEN NULL ELSE %(error)s END,
                        updated_at = now()
                    WHERE id = %(account_id)s
                    """,
                    params,
                )
        if pending_cache_updates:
            with self._noop_cache_lock:
                self._noop_sample_cache.update(pending_cache_updates)

    def prune_attempts_before(self, cutoff: datetime) -> int:
        with self._connect() as conn:
            rows = conn.execute(
                """
                DELETE FROM x_capture_attempts
                WHERE started_at < %s
                RETURNING id
                """,
                (cutoff,),
            ).fetchall()
            return len(rows)

    def list_recent_attempts(self, *, limit: int = 25) -> list[dict[str, Any]]:
        with self._connect() as conn:
            return conn.execute(
                """
                SELECT a.*, c.username, c.display_name
                FROM x_capture_attempts a
                LEFT JOIN x_capture_accounts c ON c.id = a.account_id
                ORDER BY a.started_at DESC
                LIMIT %s
                """,
                (limit,),
            ).fetchall()

    def list_recent_tasks(self, *, limit: int = 25) -> list[dict[str, Any]]:
        with self._connect() as conn:
            return conn.execute(
                """
                SELECT id, source, source_item_id, source_url, title, content, metadata, status, created_at, updated_at
                FROM tasks
                WHERE source = 'x'
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (limit,),
            ).fetchall()

    def record_worker_heartbeat(
        self,
        *,
        component: str,
        worker_id: str,
        status: str,
        success: bool,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO pipeline_worker_heartbeats (
                    component, worker_id, status, last_seen_at, last_success_at, last_error, metadata
                )
                VALUES (%s, %s, %s, now(), CASE WHEN %s THEN now() ELSE NULL END, %s, %s)
                ON CONFLICT (component, worker_id) DO UPDATE SET
                    status = EXCLUDED.status,
                    last_seen_at = EXCLUDED.last_seen_at,
                    last_success_at = CASE
                        WHEN %s THEN EXCLUDED.last_success_at
                        ELSE pipeline_worker_heartbeats.last_success_at
                    END,
                    last_error = EXCLUDED.last_error,
                    metadata = EXCLUDED.metadata,
                    updated_at = now()
                """,
                (
                    component,
                    worker_id,
                    status,
                    success,
                    (error or "")[:2000] if error else None,
                    self._Jsonb(metadata or {}),
                    success,
                ),
            )


def create_x_capture_repository(database_url: str | None = None) -> XCaptureRepository:
    if database_url is not None:
        raise ValueError("Configure ODAILY_POSTGRES_DSN instead of passing a database URL")
    if load_storage_settings().backend == "postgres":
        return PostgresXCaptureRepository()
    from .sqlite_repository import SQLiteXCaptureRepository
    return SQLiteXCaptureRepository(load_storage_settings().sqlite_path)


class InMemoryXCaptureRepository:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.settings = XCaptureSettings()
        self.accounts: dict[int, XCaptureAccount] = {}
        self._account_id = 1
        self.seen: dict[str, dict[str, Any]] = {}
        self.tasks: list[dict[str, Any]] = []
        self.attempts: list[dict[str, Any]] = []

    def get_settings(self) -> XCaptureSettings:
        return self.settings

    def update_settings(
        self,
        *,
        global_interval_seconds: int | None = None,
        max_concurrency: int | None = None,
        jitter_seconds: int | None = None,
    ) -> XCaptureSettings:
        self.settings = XCaptureSettings(
            global_interval_seconds=global_interval_seconds or self.settings.global_interval_seconds,
            max_concurrency=max_concurrency or self.settings.max_concurrency,
            jitter_seconds=jitter_seconds if jitter_seconds is not None else self.settings.jitter_seconds,
            updated_at=utc_now(),
        )
        return self.settings

    def list_accounts(self, *, include_disabled: bool = False) -> list[XCaptureAccount]:
        accounts = list(self.accounts.values())
        if not include_disabled:
            accounts = [account for account in accounts if account.enabled]
        return sorted(accounts, key=lambda item: item.username_lower)

    def create_account(
        self,
        *,
        username_or_url: str,
        display_name: str | None = None,
        write_name: str | None = None,
        interval_seconds: int | None = None,
        enabled: bool = True,
        is_ai_source: bool = False,
    ) -> XCaptureAccount:
        username = normalize_username(username_or_url)
        for account in self.accounts.values():
            if account.username_lower == username.lower():
                updated = XCaptureAccount(
                    **{
                        **asdict(account),
                        "display_name": display_name or account.display_name,
                        "write_name": normalize_write_name(write_name) or account.write_name,
                        "interval_seconds": interval_seconds,
                        "enabled": enabled,
                        "is_ai_source": is_ai_source,
                        "updated_at": utc_now(),
                    }
                )
                self.accounts[account.id] = updated
                return updated
        account = XCaptureAccount(
            id=self._account_id,
            username=username,
            username_lower=username.lower(),
            display_name=display_name,
            write_name=normalize_write_name(write_name),
            profile_url=f"https://x.com/{username}",
            enabled=enabled,
            is_ai_source=is_ai_source,
            interval_seconds=interval_seconds,
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        self._account_id += 1
        self.accounts[account.id] = account
        return account

    def update_account(
        self,
        account_id: int,
        *,
        display_name: str | None | _Unset = UNSET,
        write_name: str | None | _Unset = UNSET,
        interval_seconds: int | None | _Unset = UNSET,
        enabled: bool | None = None,
        is_ai_source: bool | None = None,
    ) -> XCaptureAccount:
        account = self.accounts.get(account_id)
        if not account:
            raise ValueError(f"X capture account not found: {account_id}")
        payload = asdict(account)
        if not isinstance(display_name, _Unset):
            payload["display_name"] = display_name
        if not isinstance(write_name, _Unset):
            payload["write_name"] = normalize_write_name(write_name)
        if not isinstance(interval_seconds, _Unset):
            payload["interval_seconds"] = interval_seconds
        if enabled is not None:
            payload["enabled"] = enabled
        if is_ai_source is not None:
            payload["is_ai_source"] = is_ai_source
        payload["updated_at"] = utc_now()
        updated = XCaptureAccount(**payload)
        self.accounts[account_id] = updated
        return updated

    def get_account_by_username(self, username_or_url: str) -> XCaptureAccount | None:
        username = normalize_lookup_username(username_or_url)
        if not username:
            return None
        for account in self.accounts.values():
            if account.username_lower == username.lower():
                return account
        return None

    def resolve_effective_author_name(
        self,
        *,
        author_username: str | None,
        author_display_name: str | None,
    ) -> str | None:
        account = self.get_account_by_username(author_username or "")
        return choose_effective_author_name(
            write_name=account.write_name if account else None,
            author_display_name=author_display_name,
            author_username=author_username,
        )

    def delete_account(self, account_id: int) -> None:
        if account_id not in self.accounts:
            raise ValueError(f"X capture account not found: {account_id}")
        del self.accounts[account_id]

    def mark_account_seeded(self, account: XCaptureAccount, tweet_ids: list[str]) -> None:
        with self._lock:
            for tweet_id in tweet_ids:
                self.seen.setdefault(tweet_id, {"account_id": account.id, "seeded": True})
            payload = asdict(account)
            payload["seeded_at"] = utc_now()
            payload["updated_at"] = utc_now()
            self.accounts[account.id] = XCaptureAccount(**payload)

    def mark_seen(self, account: XCaptureAccount, tweet_id: str, *, seeded: bool) -> bool:
        with self._lock:
            if tweet_id in self.seen:
                return False
            self.seen[tweet_id] = {"account_id": account.id, "seeded": seeded}
            return True

    def unseen_tweet_ids(self, tweet_ids: list[str]) -> set[str]:
        with self._lock:
            return {tweet_id for tweet_id in tweet_ids if tweet_id not in self.seen}

    def list_recent_seen_tweet_ids(self, *, limit: int = 50_000) -> list[str]:
        with self._lock:
            keys = list(self.seen.keys())
        return keys[-max(1, int(limit)):][::-1]

    def save_task(self, account: XCaptureAccount, record: CaptureRecord) -> int | None:
        with self._lock:
            existing = next((item for item in self.tasks if item["source_item_id"] == record.tweet_id), None)
            if existing is not None:
                return int(existing["id"])
            effective_author_name = choose_effective_author_name(
                write_name=account.write_name,
                author_display_name=record.author_display_name,
                author_username=record.author_username,
            )
            self.tasks.append(
                {
                    "id": len(self.tasks) + 1,
                    "source": "x",
                    "source_item_id": record.tweet_id,
                    "source_url": record.url,
                    "title": f"@{record.author_username}: {record.text[:80]}",
                    "content": record.text,
                    "published_at": record.created_at,
                    "metadata": {
                        **record.metadata,
                        "account_id": account.id,
                        "account_username": account.username,
                        "author_username": record.author_username,
                        "author_display_name": record.author_display_name,
                        "effective_author_name": effective_author_name,
                        "x_account_is_ai_source": account.is_ai_source,
                    },
                    "status": "pending",
                    "created_at": utc_now(),
                    "updated_at": utc_now(),
                }
            )
            return int(self.tasks[-1]["id"])

    def record_attempts_batch(self, items: Sequence[tuple[CaptureRunStats, datetime, datetime]]) -> None:
        with self._lock:
            for stats, started_at, finished_at in items:
                self._record_attempt_locked(stats, started_at=started_at, finished_at=finished_at)

    def record_attempt(self, stats: CaptureRunStats, *, started_at: datetime, finished_at: datetime) -> None:
        with self._lock:
            self._record_attempt_locked(stats, started_at=started_at, finished_at=finished_at)

    def _record_attempt_locked(self, stats: CaptureRunStats, *, started_at: datetime, finished_at: datetime) -> None:
        raw_metadata, fingerprint = _attempt_fingerprint(stats)
        metadata = {
            **raw_metadata,
            "candidate_count": stats.candidate_count,
            "seeded_count": stats.seeded_count,
        }
        previous = next(
            (
                attempt
                for attempt in self.attempts
                if attempt["account_id"] == stats.account.id
                and attempt["status"] == "success"
                and attempt["new_count"] == 0
                and attempt["saved_count"] == 0
                and attempt["finished_at"] >= finished_at - NOOP_SUCCESS_WINDOW
            ),
            None,
        )
        previous_fingerprint = None
        if previous is not None:
            previous_metadata = dict(previous["metadata"])
            previous_fingerprint = x_capture_attempt_fingerprint(
                status="success",
                candidate_count=int(previous["candidate_count"]),
                seeded_count=int(previous["seeded_count"]),
                new_count=0,
                saved_count=0,
                error=None,
                metadata=previous_metadata,
            )
        if should_sample_x_capture_attempt(
            status=stats.status,
            new_count=stats.new_count,
            saved_count=stats.saved_count,
            fingerprint=fingerprint,
            finished_at=finished_at,
            previous_finished_at=previous["finished_at"] if previous else None,
            previous_fingerprint=previous_fingerprint,
        ):
            self.attempts.insert(
                0,
                {
                    "id": len(self.attempts) + 1,
                    "account_id": stats.account.id,
                    "username_lower": stats.account.username_lower,
                    "status": stats.status,
                    "source": "fxtwitter",
                    "candidate_count": stats.candidate_count,
                    "seeded_count": stats.seeded_count,
                    "new_count": stats.new_count,
                    "saved_count": stats.saved_count,
                    "error": stats.error,
                    "started_at": started_at,
                    "finished_at": finished_at,
                    "metadata": metadata,
                },
            )
        account = self.accounts.get(stats.account.id)
        if account:
            payload = asdict(account)
            payload["last_polled_at"] = finished_at
            payload["last_success_at"] = finished_at if stats.status == "success" else account.last_success_at
            payload["last_error"] = None if stats.status == "success" else stats.error
            payload["updated_at"] = utc_now()
            self.accounts[account.id] = XCaptureAccount(**payload)

    def prune_attempts_before(self, cutoff: datetime) -> int:
        before = len(self.attempts)
        self.attempts = [attempt for attempt in self.attempts if attempt["started_at"] >= cutoff]
        return before - len(self.attempts)

    def list_recent_attempts(self, *, limit: int = 25) -> list[dict[str, Any]]:
        return self.attempts[:limit]

    def list_recent_tasks(self, *, limit: int = 25) -> list[dict[str, Any]]:
        return self.tasks[-limit:][::-1]

    def record_worker_heartbeat(
        self,
        *,
        component: str,
        worker_id: str,
        status: str,
        success: bool,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        return None


SCHEMA_SQL = PIPELINE_MONITORING_SCHEMA_SQL + CONSOLE_AUTH_SCHEMA_SQL + """
CREATE TABLE IF NOT EXISTS x_capture_settings (
    singleton_key text PRIMARY KEY DEFAULT 'global',
    global_interval_seconds integer NOT NULL DEFAULT 30 CHECK (global_interval_seconds BETWEEN 5 AND 3600),
    max_concurrency integer NOT NULL DEFAULT 2 CHECK (max_concurrency BETWEEN 1 AND 20),
    jitter_seconds integer NOT NULL DEFAULT 5 CHECK (jitter_seconds BETWEEN 0 AND 300),
    config_version bigint NOT NULL DEFAULT 1,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS x_capture_accounts (
    id bigserial PRIMARY KEY,
    username text NOT NULL,
    username_lower text NOT NULL UNIQUE,
    display_name text,
    write_name text,
    profile_url text,
    enabled boolean NOT NULL DEFAULT true,
    is_ai_source boolean NOT NULL DEFAULT false,
    monitor_group text NOT NULL DEFAULT 'high',
    interval_seconds integer CHECK (interval_seconds IS NULL OR interval_seconds BETWEEN 5 AND 3600),
    seeded_at timestamptz,
    last_polled_at timestamptz,
    last_success_at timestamptz,
    last_error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE x_capture_accounts ADD COLUMN IF NOT EXISTS write_name text;
ALTER TABLE x_capture_accounts ADD COLUMN IF NOT EXISTS is_ai_source boolean NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS x_seen_tweets (
    tweet_id text PRIMARY KEY,
    account_id bigint REFERENCES x_capture_accounts(id) ON DELETE SET NULL,
    username_lower text NOT NULL,
    seeded boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tasks (
    id bigserial PRIMARY KEY,
    source text NOT NULL,
    source_item_id text NOT NULL,
    source_url text,
    title text,
    content text NOT NULL,
    published_at timestamptz,
    raw_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    status text NOT NULL DEFAULT 'pending',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source, source_item_id)
);

CREATE TABLE IF NOT EXISTS x_capture_attempts (
    id bigserial PRIMARY KEY,
    account_id bigint REFERENCES x_capture_accounts(id) ON DELETE SET NULL,
    username_lower text NOT NULL,
    status text NOT NULL,
    source text NOT NULL DEFAULT 'fxtwitter',
    candidate_count integer NOT NULL DEFAULT 0,
    seeded_count integer NOT NULL DEFAULT 0,
    new_count integer NOT NULL DEFAULT 0,
    saved_count integer NOT NULL DEFAULT 0,
    error text,
    started_at timestamptz NOT NULL,
    finished_at timestamptz NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb
);

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS published_at timestamptz;

CREATE INDEX IF NOT EXISTS idx_x_capture_accounts_enabled ON x_capture_accounts(enabled);
CREATE INDEX IF NOT EXISTS idx_x_seen_tweets_username ON x_seen_tweets(username_lower);
CREATE INDEX IF NOT EXISTS idx_tasks_source_status_created ON tasks(source, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_x_capture_attempts_started ON x_capture_attempts(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_x_capture_attempts_noop_recent
ON x_capture_attempts(account_id, finished_at DESC, id DESC)
WHERE status = 'success' AND new_count = 0 AND saved_count = 0;

CREATE OR REPLACE FUNCTION notify_x_capture_config_changed()
RETURNS trigger AS $$
BEGIN
    PERFORM pg_notify(
        'x_capture_config_changed',
        json_build_object('table', TG_TABLE_NAME, 'op', TG_OP)::text
    );
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_x_capture_settings_notify ON x_capture_settings;
CREATE TRIGGER trg_x_capture_settings_notify
AFTER INSERT OR UPDATE OR DELETE ON x_capture_settings
FOR EACH ROW EXECUTE FUNCTION notify_x_capture_config_changed();

DROP TRIGGER IF EXISTS trg_x_capture_accounts_notify ON x_capture_accounts;
CREATE TRIGGER trg_x_capture_accounts_notify
AFTER INSERT OR UPDATE OR DELETE ON x_capture_accounts
FOR EACH ROW EXECUTE FUNCTION notify_x_capture_config_changed();

"""
