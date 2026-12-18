from __future__ import annotations

from dataclasses import asdict
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
from typing import Any, Protocol

from packages.common.pipeline_schema import CONSOLE_AUTH_SCHEMA_SQL, PIPELINE_MONITORING_SCHEMA_SQL
from packages.common.pg_native import PostgresMigration, apply_schema_migrations, connect_postgres, postgres_transaction
from packages.common.proxy_pool import ProxyPoolStatus
from packages.common.storage import load_storage_settings
from packages.x_capture.repository import utc_now
from packages.system_observability.postgres_schema import SourceStateTriggerSpec, ensure_source_state_schema, install_source_state_trigger

from .models import (
    DISCOVERY_MODE_DIRECT,
    SOURCE_GROUP_AI_SOURCE,
    SOURCE_GROUP_EXTERNAL_MEDIA,
    SOURCE_GROUP_MIXED_SOURCE,
    TASK_SOURCE_AI_SOURCE,
    TASK_SOURCE_AI_SOURCE_ALERT,
    TASK_SOURCE_EXTERNAL_MEDIA,
    TASK_SOURCE_EXTERNAL_MEDIA_ALERT,
    DiscoveredPage,
    NonMainstreamMediaSettings,
    NonMainstreamMediaSource,
    ParsedArticle,
    SiteDefinition,
    SourceRunStats,
)


CONFIG_NOTIFY_CHANNEL = "non_mainstream_media_config_changed"


def source_group_label(source_group: str) -> str:
    if source_group == SOURCE_GROUP_AI_SOURCE:
        return "AI信源"
    if source_group == SOURCE_GROUP_MIXED_SOURCE:
        return "混合信源"
    return "Crypto信源"


def write_flow_task_source(source: NonMainstreamMediaSource) -> str:
    return TASK_SOURCE_AI_SOURCE if source.source_group == SOURCE_GROUP_AI_SOURCE else TASK_SOURCE_EXTERNAL_MEDIA


def alert_only_task_source(source: NonMainstreamMediaSource) -> str:
    return TASK_SOURCE_AI_SOURCE_ALERT if source.source_group == SOURCE_GROUP_AI_SOURCE else TASK_SOURCE_EXTERNAL_MEDIA_ALERT


def write_flow_task_source_for_target(classified_target: str) -> str:
    return TASK_SOURCE_AI_SOURCE if classified_target == "ai" else TASK_SOURCE_EXTERNAL_MEDIA


def alert_only_task_source_for_target(classified_target: str) -> str:
    return TASK_SOURCE_AI_SOURCE_ALERT if classified_target == "ai" else TASK_SOURCE_EXTERNAL_MEDIA_ALERT


class NonMainstreamMediaRepository(Protocol):
    def init_schema(self) -> None: ...
    def sync_sources(self, site_definitions: list[SiteDefinition]) -> None: ...
    def get_settings(self) -> NonMainstreamMediaSettings: ...
    def update_settings(
        self,
        *,
        global_interval_seconds: int | None = None,
        jitter_seconds: int | None = None,
    ) -> NonMainstreamMediaSettings: ...
    def list_sources(self, *, include_disabled: bool = False) -> list[NonMainstreamMediaSource]: ...
    def update_source(
        self,
        source_id: int,
        *,
        enabled: bool | None = None,
        display_name: str | None = None,
        proxy_enabled: bool | None = None,
    ) -> NonMainstreamMediaSource: ...
    def mark_source_seeded(self, source: NonMainstreamMediaSource, source_item_ids: list[str]) -> None: ...
    def mark_seen(self, source: NonMainstreamMediaSource, source_item_id: str, *, seeded: bool) -> bool: ...
    def unseen_source_item_ids(self, site_key: str, source_item_ids: list[str]) -> set[str]: ...
    def save_task(
        self,
        source: NonMainstreamMediaSource,
        article: ParsedArticle,
        *,
        classified_target: str | None = None,
    ) -> int | None: ...
    def save_alert_task(
        self,
        source: NonMainstreamMediaSource,
        page: DiscoveredPage,
        *,
        classified_target: str | None = None,
        classification_metadata: dict[str, Any] | None = None,
    ) -> int | None: ...
    def record_source_run(self, stats: SourceRunStats, *, started_at: datetime, finished_at: datetime) -> None: ...
    def record_proxy_pool_status(self, status: ProxyPoolStatus) -> None: ...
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


def _row_to_settings(row: dict[str, Any]) -> NonMainstreamMediaSettings:
    return NonMainstreamMediaSettings(
        global_interval_seconds=int(row["global_interval_seconds"]),
        jitter_seconds=int(row["jitter_seconds"]),
        updated_at=row.get("updated_at"),
    )


def _row_to_source(row: dict[str, Any]) -> NonMainstreamMediaSource:
    return NonMainstreamMediaSource(
        id=int(row["id"]),
        site_key=str(row["site_key"]),
        display_name=str(row["display_name"]),
        homepage_url=str(row["homepage_url"]),
        capture_method=str(row["capture_method"]),
        pipeline_mode=str(row.get("pipeline_mode") or "write_flow"),
        source_group=str(row.get("source_group") or SOURCE_GROUP_EXTERNAL_MEDIA),
        discovery_mode=str(row.get("discovery_mode") or DISCOVERY_MODE_DIRECT),
        interval_seconds=row.get("interval_seconds"),
        enabled=bool(row["enabled"]),
        seeded_at=row.get("seeded_at"),
        last_polled_at=row.get("last_polled_at"),
        last_success_at=row.get("last_success_at"),
        last_error=row.get("last_error"),
        total_runs=int(row.get("total_runs") or 0),
        failed_runs=int(row.get("failed_runs") or 0),
        consecutive_failures=int(row.get("consecutive_failures") or 0),
        proxy_enabled=bool(row.get("proxy_enabled") or False),
        proxy_recovered=row.get("proxy_recovered"),
        last_proxy_used=row.get("last_proxy_used"),
        last_proxy_at=row.get("last_proxy_at"),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
    )


class PostgresNonMainstreamMediaRepository:
    def __init__(self, database_url: str | None = None) -> None:
        if database_url is not None:
            raise ValueError("Configure ODAILY_POSTGRES_DSN instead of passing a database URL")
        from psycopg.types.json import Jsonb

        self._Jsonb = Jsonb
        self.application_name = "odaily-non-mainstream-media"

    @contextmanager
    def _connect(self, *, autocommit: bool = False):
        with connect_postgres(schema="main", application_name=self.application_name) as conn:
            if autocommit:
                yield conn
            else:
                with postgres_transaction(conn):
                    yield conn

    def init_schema(self) -> None:
        with connect_postgres(schema="main", application_name=self.application_name) as conn:
            trigger_spec = ("non_mainstream_media_sources", ("id",), (
                "site_key", "display_name", "homepage_url", "capture_method", "pipeline_mode",
                "source_group", "discovery_mode", "interval_seconds", "enabled", "last_error",
            ))
            def apply(connection):
                connection.execute(SCHEMA_SQL)
                ensure_source_state_schema(connection)
                install_source_state_trigger(connection, SourceStateTriggerSpec(
                    schema="main",
                    table=trigger_spec[0],
                    row_id_columns=trigger_spec[1],
                    payload_columns=trigger_spec[2],
                ))

            PROXY_POOL_MIGRATION_SQL = """
            ALTER TABLE non_mainstream_media_sources
            ADD COLUMN IF NOT EXISTS total_runs integer NOT NULL DEFAULT 0;
            ALTER TABLE non_mainstream_media_sources
            ADD COLUMN IF NOT EXISTS failed_runs integer NOT NULL DEFAULT 0;
            ALTER TABLE non_mainstream_media_sources
            ADD COLUMN IF NOT EXISTS consecutive_failures integer NOT NULL DEFAULT 0;
            ALTER TABLE non_mainstream_media_sources
            ADD COLUMN IF NOT EXISTS proxy_enabled boolean NOT NULL DEFAULT false;
            ALTER TABLE non_mainstream_media_sources
            ADD COLUMN IF NOT EXISTS proxy_recovered boolean;
            ALTER TABLE non_mainstream_media_sources
            ADD COLUMN IF NOT EXISTS last_proxy_used text;
            ALTER TABLE non_mainstream_media_sources
            ADD COLUMN IF NOT EXISTS last_proxy_at timestamptz;
            CREATE TABLE IF NOT EXISTS proxy_pool_state (
                singleton_key text PRIMARY KEY CHECK (singleton_key = 'global'),
                source_url text NOT NULL,
                total_count integer NOT NULL DEFAULT 0,
                healthy_count integer NOT NULL DEFAULT 0,
                refresh_interval_seconds integer NOT NULL DEFAULT 1800,
                last_refreshed_at timestamptz,
                last_refresh_error text,
                updated_at timestamptz NOT NULL DEFAULT now()
            );
            """

            apply_schema_migrations(
                conn,
                schema="main",
                component="non_mainstream_media",
                migrations=(
                    PostgresMigration(
                        1, "non_mainstream_media_initial",
                        sha256((SCHEMA_SQL + repr(trigger_spec)).encode()).hexdigest(),
                        apply,
                    ),
                    PostgresMigration(
                        2, "non_mainstream_media_proxy_pool_and_stats",
                        sha256(PROXY_POOL_MIGRATION_SQL.encode()).hexdigest(),
                        lambda connection: connection.execute(PROXY_POOL_MIGRATION_SQL),
                    ),
                ),
            )

    def sync_sources(self, site_definitions: list[SiteDefinition]) -> None:
        if not site_definitions:
            return
        with self._connect() as conn:
            for site in site_definitions:
                conn.execute(
                    """
                    INSERT INTO non_mainstream_media_sources (
                        site_key, display_name, homepage_url, capture_method,
                        pipeline_mode, source_group, discovery_mode, interval_seconds, enabled
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, true)
                    ON CONFLICT (site_key) DO UPDATE SET
                        homepage_url = EXCLUDED.homepage_url,
                        capture_method = EXCLUDED.capture_method,
                        pipeline_mode = EXCLUDED.pipeline_mode,
                        source_group = EXCLUDED.source_group,
                        discovery_mode = EXCLUDED.discovery_mode,
                        interval_seconds = EXCLUDED.interval_seconds,
                        updated_at = now()
                    WHERE non_mainstream_media_sources.homepage_url IS DISTINCT FROM EXCLUDED.homepage_url
                       OR non_mainstream_media_sources.capture_method IS DISTINCT FROM EXCLUDED.capture_method
                       OR non_mainstream_media_sources.pipeline_mode IS DISTINCT FROM EXCLUDED.pipeline_mode
                       OR non_mainstream_media_sources.source_group IS DISTINCT FROM EXCLUDED.source_group
                       OR non_mainstream_media_sources.discovery_mode IS DISTINCT FROM EXCLUDED.discovery_mode
                       OR non_mainstream_media_sources.interval_seconds IS DISTINCT FROM EXCLUDED.interval_seconds
                    """,
                    (
                        site.site_key,
                        site.display_name,
                        site.homepage_url,
                        site.capture_method,
                        site.pipeline_mode,
                        site.source_group,
                        site.discovery_mode,
                        site.interval_seconds,
                    ),
                )

    def notify_config_changed(self) -> None:
        with self._connect() as conn:
            conn.execute("SELECT pg_notify(%s, %s)", (CONFIG_NOTIFY_CHANNEL, "manual"))

    def get_settings(self) -> NonMainstreamMediaSettings:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO non_mainstream_media_settings (singleton_key)
                VALUES ('global')
                ON CONFLICT (singleton_key) DO NOTHING
                RETURNING *
                """
            ).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM non_mainstream_media_settings WHERE singleton_key = 'global'"
                ).fetchone()
            return _row_to_settings(row)

    def update_settings(
        self,
        *,
        global_interval_seconds: int | None = None,
        jitter_seconds: int | None = None,
    ) -> NonMainstreamMediaSettings:
        current = self.get_settings()
        with self._connect() as conn:
            row = conn.execute(
                """
                UPDATE non_mainstream_media_settings
                SET global_interval_seconds = %(global_interval_seconds)s,
                    jitter_seconds = %(jitter_seconds)s,
                    config_version = config_version + 1,
                    updated_at = now()
                WHERE singleton_key = 'global'
                RETURNING *
                """,
                {
                    "global_interval_seconds": (
                        global_interval_seconds
                        if global_interval_seconds is not None
                        else current.global_interval_seconds
                    ),
                    "jitter_seconds": jitter_seconds if jitter_seconds is not None else current.jitter_seconds,
                },
            ).fetchone()
            return _row_to_settings(row)

    def list_sources(self, *, include_disabled: bool = False) -> list[NonMainstreamMediaSource]:
        where = "" if include_disabled else "WHERE enabled = true"
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT *
                FROM non_mainstream_media_sources
                {where}
                ORDER BY enabled DESC, pipeline_mode ASC, display_name ASC, site_key ASC
                """
            ).fetchall()
        return [_row_to_source(row) for row in rows]

    def update_source(
        self,
        source_id: int,
        *,
        enabled: bool | None = None,
        display_name: str | None = None,
        proxy_enabled: bool | None = None,
    ) -> NonMainstreamMediaSource:
        if enabled is None and display_name is None and proxy_enabled is None:
            raise ValueError("no fields to update")
        with self._connect() as conn:
            row = conn.execute(
                """
                UPDATE non_mainstream_media_sources
                SET enabled = COALESCE(%s, enabled),
                    display_name = COALESCE(%s, display_name),
                    proxy_enabled = COALESCE(%s, proxy_enabled),
                    proxy_recovered = CASE WHEN %s IS FALSE THEN NULL ELSE proxy_recovered END,
                    updated_at = now()
                WHERE id = %s
                RETURNING *
                """,
                (enabled, display_name, proxy_enabled, proxy_enabled, source_id),
            ).fetchone()
            if row is None:
                raise ValueError(f"non mainstream media source not found: {source_id}")
            return _row_to_source(row)

    def mark_source_seeded(self, source: NonMainstreamMediaSource, source_item_ids: list[str]) -> None:
        with self._connect() as conn:
            for source_item_id in source_item_ids:
                conn.execute(
                    """
                    INSERT INTO non_mainstream_media_seen_items (site_key, source_item_id, seeded)
                    VALUES (%s, %s, true)
                    ON CONFLICT (site_key, source_item_id) DO NOTHING
                    """,
                    (source.site_key, source_item_id),
                )
            conn.execute(
                """
                UPDATE non_mainstream_media_sources
                SET seeded_at = COALESCE(seeded_at, now()),
                    updated_at = now()
                WHERE id = %s
                """,
                (source.id,),
            )

    def mark_seen(self, source: NonMainstreamMediaSource, source_item_id: str, *, seeded: bool) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO non_mainstream_media_seen_items (site_key, source_item_id, seeded)
                VALUES (%s, %s, %s)
                ON CONFLICT (site_key, source_item_id) DO NOTHING
                RETURNING site_key
                """,
                (source.site_key, source_item_id, seeded),
            ).fetchone()
            return row is not None

    def unseen_source_item_ids(self, site_key: str, source_item_ids: list[str]) -> set[str]:
        if not source_item_ids:
            return set()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT source_item_id
                FROM non_mainstream_media_seen_items
                WHERE site_key = %s
                  AND source_item_id = ANY(%s)
                """,
                (site_key, source_item_ids),
            ).fetchall()
        seen = {str(row["source_item_id"]) for row in rows}
        return set(source_item_ids) - seen

    def save_task(
        self,
        source: NonMainstreamMediaSource,
        article: ParsedArticle,
        *,
        classified_target: str | None = None,
    ) -> int | None:
        task_source = (
            write_flow_task_source_for_target(classified_target)
            if classified_target in {"crypto", "ai"}
            else write_flow_task_source(source)
        )
        source_label = source_group_label(source.source_group)
        metadata = {
            **article.metadata,
            "site_key": source.site_key,
            "site_display_name": source.display_name,
            "capture_method": source.capture_method,
            "pipeline_mode": source.pipeline_mode,
            "source_group": source.source_group,
            "discovery_mode": source.discovery_mode,
            "source_label": source_label,
            "content_format": article.content_format,
            "author_names": article.author_names,
            "tags": article.tags,
            "categories": article.categories,
            "excerpt": article.excerpt,
            "canonical_url": article.canonical_url,
            "source_kind": task_source,
        }
        if classified_target in {"crypto", "ai"}:
            metadata["origin_source_group"] = source.source_group
            metadata["classified_target"] = classified_target
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO tasks (
                    source, source_item_id, source_url, title, content, published_at, raw_payload, metadata, status
                )
                VALUES (
                    %(task_source)s,
                    %(source_item_id)s,
                    %(source_url)s,
                    %(title)s,
                    %(content)s,
                    %(published_at)s,
                    %(raw_payload)s,
                    %(metadata)s,
                    'pending'
                )
                ON CONFLICT (source, source_item_id) DO UPDATE SET
                    updated_at = tasks.updated_at
                RETURNING id
                """,
                {
                    "source_item_id": article.canonical_url,
                    "task_source": task_source,
                    "source_url": article.canonical_url,
                    "title": article.title,
                    "content": article.content,
                    "published_at": article.published_at,
                    "raw_payload": self._Jsonb(article.raw_payload),
                    "metadata": self._Jsonb(metadata),
                },
            ).fetchone()
            return int(row["id"]) if row is not None else None

    def save_alert_task(
        self,
        source: NonMainstreamMediaSource,
        page: DiscoveredPage,
        *,
        classified_target: str | None = None,
        classification_metadata: dict[str, Any] | None = None,
    ) -> int | None:
        task_source = (
            alert_only_task_source_for_target(classified_target)
            if classified_target in {"crypto", "ai"}
            else alert_only_task_source(source)
        )
        source_label = source_group_label(source.source_group)
        content = (page.excerpt or page.title or page.detail_url).strip()
        metadata = {
            "site_key": source.site_key,
            "site_display_name": source.display_name,
            "capture_method": source.capture_method,
            "pipeline_mode": source.pipeline_mode,
            "source_group": source.source_group,
            "discovery_mode": source.discovery_mode,
            "source_label": source_label,
            "excerpt": page.excerpt,
            "published_at_raw": page.published_at_raw,
            "source_kind": task_source,
        }
        raw_payload = {
            "detail_url": page.detail_url,
            "title": page.title,
            "excerpt": page.excerpt,
            "published_at_raw": page.published_at_raw,
        }
        if page.discovery_url and page.discovery_url != page.detail_url:
            metadata["discovery_url"] = page.discovery_url
            raw_payload["discovery_url"] = page.discovery_url
        if classified_target in {"crypto", "ai"}:
            metadata["origin_source_group"] = source.source_group
            metadata["classified_target"] = classified_target
        if classification_metadata:
            metadata.update(classification_metadata)
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO tasks (
                    source, source_item_id, source_url, title, content, published_at, raw_payload, metadata, status
                )
                VALUES (
                    %(task_source)s,
                    %(source_item_id)s,
                    %(source_url)s,
                    %(title)s,
                    %(content)s,
                    %(published_at)s,
                    %(raw_payload)s,
                    %(metadata)s,
                    'pending'
                )
                ON CONFLICT (source, source_item_id) DO UPDATE SET
                    updated_at = tasks.updated_at
                RETURNING id
                """,
                {
                    "source_item_id": page.source_item_id,
                    "task_source": task_source,
                    "source_url": page.detail_url,
                    "title": page.title,
                    "content": content,
                    "published_at": page.published_at,
                    "raw_payload": self._Jsonb(raw_payload),
                    "metadata": self._Jsonb(metadata),
                },
            ).fetchone()
            return int(row["id"]) if row is not None else None

    def record_source_run(self, stats: SourceRunStats, *, started_at: datetime, finished_at: datetime) -> None:
        del started_at
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE non_mainstream_media_sources
                SET last_polled_at = %(finished_at)s,
                    last_success_at = CASE WHEN %(status)s = 'success' THEN %(finished_at)s ELSE last_success_at END,
                    last_error = CASE WHEN %(status)s = 'success' THEN NULL ELSE %(error)s END,
                    total_runs = total_runs + 1,
                    failed_runs = failed_runs + CASE WHEN %(status)s = 'success' THEN 0 ELSE 1 END,
                    consecutive_failures = CASE WHEN %(status)s = 'success' THEN 0 ELSE consecutive_failures + 1 END,
                    proxy_enabled = COALESCE(%(proxy_enabled)s, proxy_enabled),
                    proxy_recovered = CASE
                        WHEN COALESCE(%(proxy_enabled)s, proxy_enabled) THEN %(proxy_recovered)s
                        ELSE NULL
                    END,
                    last_proxy_used = COALESCE(%(proxy_used)s, last_proxy_used),
                    last_proxy_at = CASE WHEN %(proxy_used)s IS NOT NULL THEN %(finished_at)s ELSE last_proxy_at END,
                    updated_at = now()
                WHERE id = %(source_id)s
                """,
                {
                    "finished_at": finished_at,
                    "status": stats.status,
                    "error": stats.error,
                    "proxy_enabled": stats.proxy_enabled,
                    "proxy_recovered": stats.proxy_recovered,
                    "proxy_used": stats.proxy_used,
                    "source_id": stats.source.id,
                },
            )

    def record_proxy_pool_status(self, status: ProxyPoolStatus) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO proxy_pool_state (
                    singleton_key, source_url, total_count, healthy_count,
                    refresh_interval_seconds, last_refreshed_at, last_refresh_error, updated_at
                )
                VALUES ('global', %s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (singleton_key) DO UPDATE SET
                    source_url = EXCLUDED.source_url,
                    total_count = EXCLUDED.total_count,
                    healthy_count = EXCLUDED.healthy_count,
                    refresh_interval_seconds = EXCLUDED.refresh_interval_seconds,
                    last_refreshed_at = EXCLUDED.last_refreshed_at,
                    last_refresh_error = EXCLUDED.last_refresh_error,
                    updated_at = now()
                """,
                (
                    status.source_url,
                    status.total_count,
                    status.healthy_count,
                    status.refresh_interval_seconds,
                    status.last_refreshed_at,
                    status.last_refresh_error,
                ),
            )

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


def create_non_mainstream_media_repository(database_url: str | None = None) -> NonMainstreamMediaRepository:
    if database_url is not None:
        raise ValueError("Configure ODAILY_POSTGRES_DSN instead of passing a database URL")
    if load_storage_settings().backend == "postgres":
        return PostgresNonMainstreamMediaRepository()
    from .sqlite_repository import SQLiteNonMainstreamMediaRepository
    return SQLiteNonMainstreamMediaRepository(load_storage_settings().sqlite_path)


class InMemoryNonMainstreamMediaRepository:
    def __init__(self) -> None:
        self.settings = NonMainstreamMediaSettings()
        self.sources: dict[int, NonMainstreamMediaSource] = {}
        self._source_id = 1
        self.seen: dict[tuple[str, str], dict[str, Any]] = {}
        self.tasks: list[dict[str, Any]] = []
        self.heartbeats: list[dict[str, Any]] = []

    def init_schema(self) -> None:
        return None

    def sync_sources(self, site_definitions: list[SiteDefinition]) -> None:
        by_key = {source.site_key: source for source in self.sources.values()}
        for site in site_definitions:
            existing = by_key.get(site.site_key)
            if existing is None:
                source = NonMainstreamMediaSource(
                    id=self._source_id,
                    site_key=site.site_key,
                    display_name=site.display_name,
                    homepage_url=site.homepage_url,
                    capture_method=site.capture_method,
                    pipeline_mode=site.pipeline_mode,
                    source_group=site.source_group,
                    discovery_mode=site.discovery_mode,
                    interval_seconds=site.interval_seconds,
                )
                self.sources[self._source_id] = source
                self._source_id += 1
                continue
            self.sources[existing.id] = NonMainstreamMediaSource(
                **{
                    **asdict(existing),
                    "homepage_url": site.homepage_url,
                    "capture_method": site.capture_method,
                    "pipeline_mode": site.pipeline_mode,
                    "source_group": site.source_group,
                    "discovery_mode": site.discovery_mode,
                    "interval_seconds": site.interval_seconds,
                    "updated_at": utc_now(),
                }
            )

    def get_settings(self) -> NonMainstreamMediaSettings:
        return self.settings

    def update_settings(
        self,
        *,
        global_interval_seconds: int | None = None,
        jitter_seconds: int | None = None,
    ) -> NonMainstreamMediaSettings:
        self.settings = NonMainstreamMediaSettings(
            global_interval_seconds=(
                global_interval_seconds if global_interval_seconds is not None else self.settings.global_interval_seconds
            ),
            jitter_seconds=jitter_seconds if jitter_seconds is not None else self.settings.jitter_seconds,
            updated_at=utc_now(),
        )
        return self.settings

    def list_sources(self, *, include_disabled: bool = False) -> list[NonMainstreamMediaSource]:
        sources = list(self.sources.values())
        if not include_disabled:
            sources = [source for source in sources if source.enabled]
        return sorted(sources, key=lambda item: (not item.enabled, item.display_name, item.site_key))

    def update_source(
        self,
        source_id: int,
        *,
        enabled: bool | None = None,
        display_name: str | None = None,
        proxy_enabled: bool | None = None,
    ) -> NonMainstreamMediaSource:
        source = self.sources[source_id]
        if enabled is None and display_name is None and proxy_enabled is None:
            raise ValueError("no fields to update")
        updated = NonMainstreamMediaSource(
            **{
                **asdict(source),
                "enabled": source.enabled if enabled is None else enabled,
                "display_name": source.display_name if display_name is None else display_name,
                "proxy_enabled": source.proxy_enabled if proxy_enabled is None else proxy_enabled,
                "proxy_recovered": None if proxy_enabled is False else source.proxy_recovered,
                "updated_at": utc_now(),
            }
        )
        self.sources[source_id] = updated
        return updated

    def mark_source_seeded(self, source: NonMainstreamMediaSource, source_item_ids: list[str]) -> None:
        for source_item_id in source_item_ids:
            self.seen.setdefault((source.site_key, source_item_id), {"seeded": True, "created_at": utc_now()})
        current = self.sources[source.id]
        self.sources[source.id] = NonMainstreamMediaSource(
            **{
                **asdict(current),
                "seeded_at": current.seeded_at or utc_now(),
                "updated_at": utc_now(),
            }
        )

    def mark_seen(self, source: NonMainstreamMediaSource, source_item_id: str, *, seeded: bool) -> bool:
        key = (source.site_key, source_item_id)
        if key in self.seen:
            return False
        self.seen[key] = {"seeded": seeded, "created_at": utc_now()}
        return True

    def unseen_source_item_ids(self, site_key: str, source_item_ids: list[str]) -> set[str]:
        return {
            source_item_id
            for source_item_id in source_item_ids
            if (site_key, source_item_id) not in self.seen
        }

    def save_task(
        self,
        source: NonMainstreamMediaSource,
        article: ParsedArticle,
        *,
        classified_target: str | None = None,
    ) -> int | None:
        task_source = (
            write_flow_task_source_for_target(classified_target)
            if classified_target in {"crypto", "ai"}
            else write_flow_task_source(source)
        )
        source_label = source_group_label(source.source_group)
        if any(
            item["source"] == task_source and item["source_item_id"] == article.canonical_url
            for item in self.tasks
        ):
            return None
        metadata = {
            **article.metadata,
            "site_key": source.site_key,
            "site_display_name": source.display_name,
            "capture_method": source.capture_method,
            "pipeline_mode": source.pipeline_mode,
            "source_group": source.source_group,
            "discovery_mode": source.discovery_mode,
            "source_label": source_label,
            "content_format": article.content_format,
            "author_names": article.author_names,
            "tags": article.tags,
            "categories": article.categories,
            "excerpt": article.excerpt,
            "canonical_url": article.canonical_url,
            "source_kind": task_source,
        }
        if classified_target in {"crypto", "ai"}:
            metadata["origin_source_group"] = source.source_group
            metadata["classified_target"] = classified_target
        self.tasks.append(
            {
                "id": len(self.tasks) + 1,
                "source": task_source,
                "source_item_id": article.canonical_url,
                "source_url": article.canonical_url,
                "title": article.title,
                "content": article.content,
                "published_at": article.published_at,
                "metadata": metadata,
                "raw_payload": article.raw_payload,
                "status": "pending",
            }
        )
        return int(self.tasks[-1]["id"])

    def save_alert_task(
        self,
        source: NonMainstreamMediaSource,
        page: DiscoveredPage,
        *,
        classified_target: str | None = None,
        classification_metadata: dict[str, Any] | None = None,
    ) -> int | None:
        task_source = (
            alert_only_task_source_for_target(classified_target)
            if classified_target in {"crypto", "ai"}
            else alert_only_task_source(source)
        )
        source_label = source_group_label(source.source_group)
        if any(
            item["source"] == task_source and item["source_item_id"] == page.source_item_id
            for item in self.tasks
        ):
            return None
        metadata = {
            "site_key": source.site_key,
            "site_display_name": source.display_name,
            "capture_method": source.capture_method,
            "pipeline_mode": source.pipeline_mode,
            "source_group": source.source_group,
            "discovery_mode": source.discovery_mode,
            "source_label": source_label,
            "excerpt": page.excerpt,
            "published_at_raw": page.published_at_raw,
            "source_kind": task_source,
        }
        raw_payload = {
            "detail_url": page.detail_url,
            "title": page.title,
            "excerpt": page.excerpt,
            "published_at_raw": page.published_at_raw,
        }
        if page.discovery_url and page.discovery_url != page.detail_url:
            metadata["discovery_url"] = page.discovery_url
            raw_payload["discovery_url"] = page.discovery_url
        if classified_target in {"crypto", "ai"}:
            metadata["origin_source_group"] = source.source_group
            metadata["classified_target"] = classified_target
        if classification_metadata:
            metadata.update(classification_metadata)
        self.tasks.append(
            {
                "id": len(self.tasks) + 1,
                "source": task_source,
                "source_item_id": page.source_item_id,
                "source_url": page.detail_url,
                "title": page.title,
                "content": page.excerpt or page.title or page.detail_url,
                "published_at": page.published_at,
                "metadata": metadata,
                "raw_payload": raw_payload,
                "status": "pending",
            }
        )
        return int(self.tasks[-1]["id"])

    def record_source_run(self, stats: SourceRunStats, *, started_at: datetime, finished_at: datetime) -> None:
        del started_at
        current = self.sources[stats.source.id]
        next_proxy_enabled = current.proxy_enabled if stats.proxy_enabled is None else stats.proxy_enabled
        self.sources[stats.source.id] = NonMainstreamMediaSource(
            **{
                **asdict(current),
                "last_polled_at": finished_at,
                "last_success_at": finished_at if stats.status == "success" else current.last_success_at,
                "last_error": None if stats.status == "success" else stats.error,
                "total_runs": current.total_runs + 1,
                "failed_runs": current.failed_runs + (0 if stats.status == "success" else 1),
                "consecutive_failures": 0 if stats.status == "success" else current.consecutive_failures + 1,
                "proxy_enabled": next_proxy_enabled,
                "proxy_recovered": stats.proxy_recovered if next_proxy_enabled else None,
                "last_proxy_used": stats.proxy_used or current.last_proxy_used,
                "last_proxy_at": finished_at if stats.proxy_used else current.last_proxy_at,
                "updated_at": utc_now(),
            }
        )

    def record_proxy_pool_status(self, status: ProxyPoolStatus) -> None:
        self.proxy_pool_status = status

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
        self.heartbeats.append(
            {
                "component": component,
                "worker_id": worker_id,
                "status": status,
                "success": success,
                "error": error,
                "metadata": metadata or {},
            }
        )


SCHEMA_SQL = PIPELINE_MONITORING_SCHEMA_SQL + CONSOLE_AUTH_SCHEMA_SQL + """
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

CREATE TABLE IF NOT EXISTS non_mainstream_media_settings (
    singleton_key text PRIMARY KEY DEFAULT 'global',
    global_interval_seconds integer NOT NULL DEFAULT 60 CHECK (global_interval_seconds BETWEEN 10 AND 3600),
    jitter_seconds integer NOT NULL DEFAULT 5 CHECK (jitter_seconds BETWEEN 0 AND 300),
    config_version bigint NOT NULL DEFAULT 1,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS non_mainstream_media_sources (
    id bigserial PRIMARY KEY,
    site_key text NOT NULL UNIQUE,
    display_name text NOT NULL,
    homepage_url text NOT NULL,
    capture_method text NOT NULL CHECK (capture_method IN ('html_request', 'browser_render')),
    pipeline_mode text NOT NULL DEFAULT 'write_flow',
    source_group text NOT NULL DEFAULT 'external_media',
    discovery_mode text NOT NULL DEFAULT 'direct',
    interval_seconds integer,
    enabled boolean NOT NULL DEFAULT true,
    seeded_at timestamptz,
    last_polled_at timestamptz,
    last_success_at timestamptz,
    last_error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE non_mainstream_media_sources
ADD COLUMN IF NOT EXISTS pipeline_mode text NOT NULL DEFAULT 'write_flow';

ALTER TABLE non_mainstream_media_sources
ADD COLUMN IF NOT EXISTS source_group text NOT NULL DEFAULT 'external_media';

ALTER TABLE non_mainstream_media_sources
ADD COLUMN IF NOT EXISTS discovery_mode text NOT NULL DEFAULT 'direct';

ALTER TABLE non_mainstream_media_sources
ADD COLUMN IF NOT EXISTS interval_seconds integer;

ALTER TABLE non_mainstream_media_sources
ADD COLUMN IF NOT EXISTS total_runs integer NOT NULL DEFAULT 0;

ALTER TABLE non_mainstream_media_sources
ADD COLUMN IF NOT EXISTS failed_runs integer NOT NULL DEFAULT 0;

ALTER TABLE non_mainstream_media_sources
ADD COLUMN IF NOT EXISTS consecutive_failures integer NOT NULL DEFAULT 0;

ALTER TABLE non_mainstream_media_sources
ADD COLUMN IF NOT EXISTS proxy_enabled boolean NOT NULL DEFAULT false;

ALTER TABLE non_mainstream_media_sources
ADD COLUMN IF NOT EXISTS proxy_recovered boolean;

ALTER TABLE non_mainstream_media_sources
ADD COLUMN IF NOT EXISTS last_proxy_used text;

ALTER TABLE non_mainstream_media_sources
ADD COLUMN IF NOT EXISTS last_proxy_at timestamptz;

CREATE TABLE IF NOT EXISTS proxy_pool_state (
    singleton_key text PRIMARY KEY CHECK (singleton_key = 'global'),
    source_url text NOT NULL,
    total_count integer NOT NULL DEFAULT 0,
    healthy_count integer NOT NULL DEFAULT 0,
    refresh_interval_seconds integer NOT NULL DEFAULT 1800,
    last_refreshed_at timestamptz,
    last_refresh_error text,
    updated_at timestamptz NOT NULL DEFAULT now()
);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'non_mainstream_media_sources_pipeline_mode_check'
    ) THEN
        ALTER TABLE non_mainstream_media_sources
        ADD CONSTRAINT non_mainstream_media_sources_pipeline_mode_check
        CHECK (pipeline_mode IN ('write_flow', 'alert_only'));
    END IF;
END
$$;

ALTER TABLE non_mainstream_media_sources
    DROP CONSTRAINT IF EXISTS non_mainstream_media_sources_source_group_check;
ALTER TABLE non_mainstream_media_sources
    ADD CONSTRAINT non_mainstream_media_sources_source_group_check
    CHECK (source_group IN ('external_media', 'ai_source', 'mixed_source'));

ALTER TABLE non_mainstream_media_sources
    DROP CONSTRAINT IF EXISTS non_mainstream_media_sources_discovery_mode_check;
ALTER TABLE non_mainstream_media_sources
    ADD CONSTRAINT non_mainstream_media_sources_discovery_mode_check
    CHECK (discovery_mode IN ('direct', 'telegram_primary_direct_fallback'));

ALTER TABLE non_mainstream_media_sources
    DROP CONSTRAINT IF EXISTS non_mainstream_media_sources_interval_seconds_check;
ALTER TABLE non_mainstream_media_sources
    ADD CONSTRAINT non_mainstream_media_sources_interval_seconds_check
    CHECK (interval_seconds IS NULL OR interval_seconds BETWEEN 5 AND 3600);

CREATE TABLE IF NOT EXISTS non_mainstream_media_seen_items (
    id bigserial PRIMARY KEY,
    site_key text NOT NULL REFERENCES non_mainstream_media_sources(site_key) ON DELETE CASCADE,
    source_item_id text NOT NULL,
    seeded boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (site_key, source_item_id)
);

CREATE INDEX IF NOT EXISTS idx_tasks_non_mainstream_status_created
ON tasks(source, status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_non_mainstream_sources_enabled
ON non_mainstream_media_sources(enabled, site_key);

CREATE INDEX IF NOT EXISTS idx_non_mainstream_seen_site_key
ON non_mainstream_media_seen_items(site_key, created_at DESC);

CREATE OR REPLACE FUNCTION notify_non_mainstream_media_config_changed()
RETURNS trigger AS $$
BEGIN
    PERFORM pg_notify(
        'non_mainstream_media_config_changed',
        json_build_object('table', TG_TABLE_NAME, 'op', TG_OP)::text
    );
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_non_mainstream_media_settings_notify ON non_mainstream_media_settings;
CREATE TRIGGER trg_non_mainstream_media_settings_notify
AFTER INSERT OR UPDATE OR DELETE ON non_mainstream_media_settings
FOR EACH ROW EXECUTE FUNCTION notify_non_mainstream_media_config_changed();

DROP TRIGGER IF EXISTS trg_non_mainstream_media_sources_notify ON non_mainstream_media_sources;
CREATE TRIGGER trg_non_mainstream_media_sources_notify
AFTER INSERT OR DELETE OR UPDATE OF display_name, homepage_url, capture_method, pipeline_mode, source_group, discovery_mode, interval_seconds, enabled ON non_mainstream_media_sources
FOR EACH ROW EXECUTE FUNCTION notify_non_mainstream_media_config_changed();

"""
