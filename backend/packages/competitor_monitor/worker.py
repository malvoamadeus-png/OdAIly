from __future__ import annotations

import os
import signal
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from types import FrameType
from typing import Iterator
from uuid import uuid4

from packages.common.config import CompetitorMonitorSettings
from packages.common.freshness import evaluate_source_freshness
from packages.common.heartbeat import HeartbeatThrottle
from packages.common.paths import get_paths
from packages.common.source_exclusions import SourceExclusionMatcher
from packages.local_pipeline.client import LocalPipelineClient
from packages.x_processing.searcher import SearchCache, SearchDocument

from .blockbeats_key_config import (
    error_payload_summary,
    load_blockbeats_key_config,
    record_blockbeats_auto_register_status,
    record_blockbeats_key_status,
    save_blockbeats_key,
)
from .blockbeats_registration import register_blockbeats_key
from .fetchers import BlockbeatsQuotaError, NewsflashItem
from .fetchers import fetch_blockbeats, fetch_jinse, fetch_odaily, fetch_panews
from .events import NewsflashEventAggregator
from .original_source import CompetitorOriginalSourceResolver, classify_original_source_url
from .repository import CompetitorMonitorRepository, parse_datetime, parse_newsflash_published_at


NEWSFLASH_SOURCES = ("blockbeats", "panews", "jinse", "odaily")
NON_ALERTING_HEARTBEAT_FAILED_SOURCES = {"blockbeats"}
MAX_IN_MEMORY_CACHE_ENTRIES = 1000


class EventAssignmentTimeout(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class CompetitorRunResult:
    fetched: int
    task_inserted: int
    reference_inserted: int
    events_updated: int
    event_elapsed_seconds: float
    event_error: str | None
    expired_for_tasks: int
    expired_for_tasks_by_source: dict[str, int]
    failed_sources: dict[str, str]
    fetched_by_source: dict[str, int]
    sample_titles_by_source: dict[str, list[str]]


class CompetitorMonitorWorker:
    def __init__(
        self,
        *,
        repository: CompetitorMonitorRepository,
        settings: CompetitorMonitorSettings,
        pipeline_client: LocalPipelineClient | None = None,
        exclusion_matcher: SourceExclusionMatcher | None = None,
        original_source_resolver: CompetitorOriginalSourceResolver | None = None,
    ) -> None:
        self.repository = repository
        self.settings = settings
        self.pipeline_client = pipeline_client
        self.exclusion_matcher = exclusion_matcher
        self.original_source_resolver = original_source_resolver or CompetitorOriginalSourceResolver(
            timeout_seconds=settings.request_timeout_seconds,
            freshness_window_seconds=settings.processing_freshness_window_seconds,
            exclusion_matcher=exclusion_matcher,
        )
        self._panews_detail_cache: dict[str, dict] = {}
        self._origin_resolution_cache: dict[tuple[str, str], str] = {}
        self.worker_id = f"competitor_monitor-{os.getpid()}"
        self._event_aggregator: NewsflashEventAggregator | None = None
        self._search_cache = SearchCache(_search_cache_path_for_repository(self.repository))
        self._heartbeat = HeartbeatThrottle(
            component="competitor_monitor",
            worker_id=self.worker_id,
            writer=lambda component, worker_id, status, success, error, metadata: self.repository.record_worker_heartbeat(
                component=component,
                worker_id=worker_id,
                status=status,
                success=success,
                error=error,
                metadata=metadata,
            ),
        )

    def run_once(self) -> CompetitorRunResult:
        items = []
        failed: dict[str, str] = {}
        fetched_by_source = {source: 0 for source in NEWSFLASH_SOURCES}
        sample_titles_by_source: dict[str, list[str]] = {source: [] for source in NEWSFLASH_SOURCES}
        try:
            fetchers = {
                "blockbeats": self._fetch_blockbeats_items,
                "panews": self._fetch_panews_items,
                "jinse": lambda: fetch_jinse(timeout_seconds=self.settings.request_timeout_seconds),
                "odaily": lambda: fetch_odaily(timeout_seconds=self.settings.request_timeout_seconds),
            }
            for source, fn in fetchers.items():
                try:
                    source_items = fn()
                    fetched_by_source[source] = len(source_items)
                    sample_titles_by_source[source] = [item.title for item in source_items[:3]]
                    if not source_items:
                        print(f"[odaily] competitor monitor source empty source={source}")
                    items.extend(source_items)
                except Exception as exc:
                    failed[source] = str(exc)
                    print(f"[odaily] competitor monitor source failed source={source} error={exc}")
            event_items, excluded_event_items = self._split_event_items(items)
            pipeline_items = self._exclude_pipeline_items(items)
            if excluded_event_items and hasattr(self.repository, "record_event_exclusions"):
                self.repository.record_event_exclusions(excluded_event_items)
            event_elapsed_seconds = 0.0
            event_error = None
            event_started = time.monotonic()
            try:
                event_ids = self._assign_events(event_items)
            except Exception as exc:
                event_error = str(exc)
                event_ids = set()
                print(f"[odaily] competitor event aggregation failed error={exc}")
            finally:
                event_elapsed_seconds = time.monotonic() - event_started
            task_items, expired_for_tasks, expired_for_tasks_by_source, pending_resolution_updates = (
                self._resolve_pipeline_items(pipeline_items)
            )
            if self.pipeline_client is None:
                task_count, reference_count = self.repository.save_items(task_items)
            else:
                task_records, reference_count = self.repository.save_items_for_pipeline(task_items)
                for item, task_id in task_records:
                    self.pipeline_client.submit_job(
                        job_type="write_flow",
                        task_id=task_id,
                        source=item.source,
                        source_item_id=item.source_item_id,
                    )
                task_count = len(task_records)
            if pending_resolution_updates:
                resolution_cache = getattr(self, "_origin_resolution_cache", None)
                if resolution_cache is None:
                    resolution_cache = {}
                    self._origin_resolution_cache = resolution_cache
                resolution_cache.update(pending_resolution_updates)
                self._trim_cache(resolution_cache)
            self._mirror_odaily_references(task_items)
            result = CompetitorRunResult(
                fetched=len(items),
                task_inserted=task_count,
                reference_inserted=reference_count,
                events_updated=len(event_ids),
                event_elapsed_seconds=event_elapsed_seconds,
                event_error=event_error,
                expired_for_tasks=expired_for_tasks,
                expired_for_tasks_by_source=expired_for_tasks_by_source,
                failed_sources=failed,
                fetched_by_source=fetched_by_source,
                sample_titles_by_source=sample_titles_by_source,
            )
        except Exception as exc:
            result = CompetitorRunResult(
                fetched=len(items),
                task_inserted=0,
                reference_inserted=0,
                events_updated=0,
                event_elapsed_seconds=0.0,
                event_error=None,
                expired_for_tasks=0,
                expired_for_tasks_by_source={source: 0 for source in NEWSFLASH_SOURCES},
                failed_sources={"worker": str(exc)},
                fetched_by_source=fetched_by_source,
                sample_titles_by_source=sample_titles_by_source,
            )
            self._record_heartbeat(result)
            raise
        self._record_heartbeat(result)
        return result

    def run_forever(self) -> None:
        print("[odaily] competitor monitor started")
        while True:
            try:
                result = self.run_once()
                print(
                    "[odaily] competitor monitor round "
                    f"fetched={result.fetched} tasks={result.task_inserted} references={result.reference_inserted} "
                    f"events={result.events_updated} "
                    f"expired_for_tasks={result.expired_for_tasks} "
                    f"event_elapsed_seconds={result.event_elapsed_seconds:.1f} "
                    f"event_error={result.event_error or '-'} "
                    f"fetched_by_source={result.fetched_by_source} "
                    f"expired_for_tasks_by_source={result.expired_for_tasks_by_source} "
                    f"failed={result.failed_sources}"
                )
            except Exception as exc:
                print(f"[odaily] competitor monitor round failed: {exc}")
            time.sleep(self.settings.fetch_interval_seconds)

    def _split_event_items(self, items: list[NewsflashItem]) -> tuple[list[NewsflashItem], list[NewsflashItem]]:
        if self.exclusion_matcher is None:
            return items, []
        included: list[NewsflashItem] = []
        excluded: list[NewsflashItem] = []
        for item in items:
            matched = self.exclusion_matcher.is_excluded(
                scopes=["competitor"],
                title_texts=self._exclusion_title_texts(item),
                body_texts=self._exclusion_content_texts(item),
            )
            (excluded if matched else included).append(item)
        return included, excluded

    def _exclude_pipeline_items(self, items: list[NewsflashItem]) -> list[NewsflashItem]:
        if self.exclusion_matcher is None:
            return items
        return [
            item
            for item in items
            if item.source == "odaily"
            or not self.exclusion_matcher.is_excluded(
                scopes=["competitor"],
                title_texts=self._exclusion_title_texts(item),
                body_texts=self._exclusion_content_texts(item),
            )
        ]

    @staticmethod
    def _exclusion_title_texts(item: NewsflashItem) -> list[str | None]:
        return [getattr(item, "exclusion_title", None) or item.title]

    @staticmethod
    def _exclusion_content_texts(item: NewsflashItem) -> list[str | None]:
        return [getattr(item, "exclusion_content", None) or item.content]

    def _exclude_items(self, items: list[NewsflashItem]) -> list[NewsflashItem]:
        """Compatibility wrapper for callers that still expect task-pipeline filtering."""
        return self._exclude_pipeline_items(items)

    def _fetch_blockbeats_items(self) -> list[NewsflashItem]:
        config = load_blockbeats_key_config()
        api_key = config.api_key or self.settings.blockbeats_api_key
        if not api_key:
            error = "Missing BLOCKBEATS_API_KEY"
            record_blockbeats_key_status("missing_key", error=error)
            return self._register_and_fetch_blockbeats(
                failure=RuntimeError(error),
                reason="missing_key",
            )
        try:
            items = fetch_blockbeats(api_key=api_key, timeout_seconds=self.settings.request_timeout_seconds)
        except BlockbeatsQuotaError as exc:
            record_blockbeats_key_status(
                "quota_exhausted",
                error=str(exc),
                error_payload=error_payload_summary(exc.payload),
            )
            return self._register_and_fetch_blockbeats(failure=exc, reason="quota_exhausted")
        except Exception as exc:
            record_blockbeats_key_status("request_failed", error=str(exc))
            raise
        record_blockbeats_key_status("ok")
        return items

    def _register_and_fetch_blockbeats(
        self,
        *,
        failure: Exception,
        reason: str,
    ) -> list[NewsflashItem]:
        if not self.settings.blockbeats_auto_register_enabled:
            status = "missing_key" if reason == "missing_key" else "quota_exhausted"
            record_blockbeats_key_status(status, error=str(failure), error_payload=error_payload_summary(getattr(failure, "payload", None)))
            raise failure
        if not self._auto_register_allowed():
            raise failure

        record_blockbeats_auto_register_status("running")
        try:
            result = register_blockbeats_key(
                verification_timeout_seconds=self.settings.blockbeats_registration_timeout_seconds,
                request_timeout_seconds=self.settings.request_timeout_seconds,
            )
            save_blockbeats_key(result.api_key, updated_by="competitor-monitor-worker")
            record_blockbeats_auto_register_status("succeeded")
        except Exception as exc:
            record_blockbeats_auto_register_status(
                "failed",
                error=str(exc),
                error_payload=error_payload_summary(getattr(exc, "payload", None)),
            )
            raise RuntimeError(f"Automatic BlockBeats key registration failed: {exc}") from exc

        try:
            items = fetch_blockbeats(
                api_key=result.api_key,
                timeout_seconds=self.settings.request_timeout_seconds,
            )
        except BlockbeatsQuotaError as exc:
            record_blockbeats_key_status(
                "quota_exhausted",
                error=str(exc),
                error_payload=error_payload_summary(exc.payload),
            )
            raise
        except Exception as exc:
            record_blockbeats_key_status("request_failed", error=str(exc))
            raise
        record_blockbeats_key_status("ok")
        return items

    def _auto_register_allowed(self) -> bool:
        config = load_blockbeats_key_config()
        if config.auto_register_status != "failed" or not config.last_auto_register_at:
            return True
        try:
            last_attempt = datetime.fromisoformat(config.last_auto_register_at)
            elapsed = (datetime.now(UTC) - last_attempt).total_seconds()
        except ValueError:
            return True
        return elapsed >= self.settings.blockbeats_auto_register_cooldown_seconds

    def _fetch_panews_items(self) -> list[NewsflashItem]:
        cache = getattr(self, "_panews_detail_cache", None)
        if cache is None:
            cache = {}
            self._panews_detail_cache = cache
        items = fetch_panews(
            timeout_seconds=self.settings.request_timeout_seconds,
            detail_cache=cache,
        )
        self._trim_cache(cache)
        return items

    @staticmethod
    def _trim_cache(cache: dict, max_entries: int = MAX_IN_MEMORY_CACHE_ENTRIES) -> None:
        while len(cache) > max_entries:
            oldest_key = next(iter(cache))
            cache.pop(oldest_key, None)

    def _resolve_pipeline_items(
        self,
        items: list[NewsflashItem],
    ) -> tuple[list[NewsflashItem], int, dict[str, int], dict[tuple[str, str], str]]:
        resolver = getattr(self, "original_source_resolver", None)
        if resolver is None:
            kept, expired_count, expired_by_source = self._filter_items_for_tasks(items)
            return kept, expired_count, expired_by_source, {}

        resolution_cache = getattr(self, "_origin_resolution_cache", None)
        if resolution_cache is None:
            resolution_cache = {}
            self._origin_resolution_cache = resolution_cache

        existing_lookup = getattr(self.repository, "list_existing_task_keys", None)
        lookup_keys: list[tuple[str, str]] = []
        for item in items:
            if item.source == "odaily":
                continue
            lookup_keys.append((item.source, item.source_item_id))
            target = classify_original_source_url(item.source_url)
            if target is not None and target.expected_task_key is not None:
                lookup_keys.append(target.expected_task_key)
        existing_task_keys: set[tuple[str, str]] = (
            existing_lookup(lookup_keys) if callable(existing_lookup) and lookup_keys else set()
        )

        kept: list[NewsflashItem] = []
        pending_updates: dict[tuple[str, str], str] = {}
        expired_by_source = {source: 0 for source in NEWSFLASH_SOURCES}
        expired_count = 0
        reference_time = None
        seen_target_keys: set[tuple[str, str]] = set()
        expired_target_keys: set[tuple[str, str]] = set()

        for item in items:
            if item.source == "odaily":
                kept.append(item)
                continue

            item_key = (item.source, item.source_item_id)
            if item_key in resolution_cache:
                continue

            competitor_published_at = parse_newsflash_published_at(item.source, item.published_at)
            competitor_check = evaluate_source_freshness(
                competitor_published_at,
                reference_time=reference_time,
                window_seconds=self.settings.processing_freshness_window_seconds,
            )
            reference_time = competitor_check.reference_time

            target = classify_original_source_url(item.source_url)
            if target is None:
                if competitor_check.is_fresh:
                    kept.append(item)
                    if item_key in existing_task_keys:
                        pending_updates[item_key] = "fallback_existing"
                    continue
                expired_count += 1
                expired_by_source[item.source] = expired_by_source.get(item.source, 0) + 1
                self._log_freshness_skip(item, competitor_check)
                continue

            # If this competitor fallback row already exists, do not re-fetch its original link.
            if item_key in existing_task_keys:
                pending_updates[item_key] = "fallback_existing"
                continue

            target_key = target.expected_task_key
            if target_key is not None and target_key in existing_task_keys:
                pending_updates[item_key] = "already_exists"
                continue
            if target_key is not None and target_key in seen_target_keys:
                pending_updates[item_key] = "deduped_in_round"
                continue
            if target_key is not None and target_key in expired_target_keys:
                expired_count += 1
                expired_by_source[item.source] = expired_by_source.get(item.source, 0) + 1
                pending_updates[item_key] = "expired"
                continue

            # Skip calling FXTwitter / external sites for obviously stale competitor flashes.
            if not competitor_check.is_fresh:
                expired_count += 1
                expired_by_source[item.source] = expired_by_source.get(item.source, 0) + 1
                self._log_freshness_skip(item, competitor_check)
                continue

            resolution = resolver.resolve(item, reference_time=reference_time)
            if resolution.status == "upgraded" and resolution.item is not None:
                upgraded = resolution.item
                upgraded_key = (upgraded.source, upgraded.source_item_id)
                if upgraded_key in existing_task_keys or upgraded_key in seen_target_keys:
                    pending_updates[item_key] = "already_exists"
                    continue
                seen_target_keys.add(upgraded_key)
                if target_key is not None:
                    seen_target_keys.add(target_key)
                pending_updates[item_key] = "upgraded"
                kept.append(upgraded)
                continue
            if resolution.status == "expired":
                expired_count += 1
                expired_by_source[item.source] = expired_by_source.get(item.source, 0) + 1
                if target_key is not None:
                    expired_target_keys.add(target_key)
                resolution_cache[item_key] = "expired"
                continue
            if resolution.status == "excluded":
                resolution_cache[item_key] = "excluded"
                continue

            # Fallback to competitor rewrite path (preserving external source_url).
            pending_updates[item_key] = "fallback"
            kept.append(item)

        self._trim_cache(resolution_cache)
        return kept, expired_count, expired_by_source, pending_updates

    @staticmethod
    def _log_freshness_skip(item: NewsflashItem, check) -> None:
        delay = int(check.delay_seconds) if check.delay_seconds is not None else "-"
        published = check.published_at.isoformat() if check.published_at else "-"
        print(
            "[odaily] competitor monitor freshness skipped task "
            f"source={item.source} source_item_id={item.source_item_id} "
            f"published_at={published} delay_seconds={delay} "
            f"window_seconds={check.window_seconds} action=skip_tasks_keep_newsflash"
        )

    def _filter_items_for_tasks(self, items: list[NewsflashItem]) -> tuple[list[NewsflashItem], int, dict[str, int]]:
        kept: list[NewsflashItem] = []
        expired_by_source = {source: 0 for source in NEWSFLASH_SOURCES}
        expired_count = 0
        reference_time = None
        for item in items:
            if item.source == "odaily":
                kept.append(item)
                continue
            published_at = parse_newsflash_published_at(item.source, item.published_at)
            check = evaluate_source_freshness(
                published_at,
                reference_time=reference_time,
                window_seconds=self.settings.processing_freshness_window_seconds,
            )
            reference_time = check.reference_time
            if check.is_fresh:
                kept.append(item)
                continue
            expired_count += 1
            expired_by_source[item.source] = expired_by_source.get(item.source, 0) + 1
            self._log_freshness_skip(item, check)
        return kept, expired_count, expired_by_source

    def _record_heartbeat(self, result: CompetitorRunResult) -> None:
        if not hasattr(self.repository, "record_worker_heartbeat"):
            return
        try:
            alerting_failed_sources = {
                source: error
                for source, error in result.failed_sources.items()
                if source not in NON_ALERTING_HEARTBEAT_FAILED_SOURCES
            }
            non_alerting_failed_sources = {
                source: error
                for source, error in result.failed_sources.items()
                if source in NON_ALERTING_HEARTBEAT_FAILED_SOURCES
            }
            success = not bool(alerting_failed_sources)
            self._heartbeat.send(
                status="ok" if success else "failed",
                success=success,
                error=str(alerting_failed_sources) if alerting_failed_sources else None,
                metadata={
                    "fetched": result.fetched,
                    "task_inserted": result.task_inserted,
                    "reference_inserted": result.reference_inserted,
                    "events_updated": result.events_updated,
                    "expired_for_tasks": result.expired_for_tasks,
                    "event_elapsed_seconds": round(result.event_elapsed_seconds, 3),
                    "event_error": result.event_error,
                    "fetched_by_source": result.fetched_by_source,
                    "expired_for_tasks_by_source": result.expired_for_tasks_by_source,
                    "sample_titles_by_source": result.sample_titles_by_source,
                    "failed_sources": result.failed_sources,
                    "alerting_failed_sources": alerting_failed_sources,
                    "non_alerting_failed_sources": non_alerting_failed_sources,
                    "event_assignment_timeout_seconds": self.settings.event_assignment_timeout_seconds,
                },
            )
        except Exception as exc:
            print(f"[odaily] competitor monitor heartbeat failed: {exc}")

    def _assign_events(self, items: list[NewsflashItem]) -> set[str]:
        if not hasattr(self.repository, "upsert_newsflash_items"):
            return set()
        if not items:
            return set()
        if self._event_aggregator is None:
            self._event_aggregator = NewsflashEventAggregator(repository=self.repository, settings=self.settings)
        print(
            "[odaily] competitor event aggregation started "
            f"items={len(items)} timeout_seconds={self.settings.event_assignment_timeout_seconds}"
        )
        started = time.monotonic()
        try:
            with _event_assignment_deadline(self.settings.event_assignment_timeout_seconds):
                event_ids = self._event_aggregator.assign_items(items)
        finally:
            elapsed = time.monotonic() - started
            print(f"[odaily] competitor event aggregation finished elapsed_seconds={elapsed:.1f}")
        return event_ids

    def _mirror_odaily_references(self, items: list[NewsflashItem]) -> None:
        odaily_documents = [
            SearchDocument(
                doc_type="odaily_reference",
                doc_id=item.source_item_id,
                title=item.title,
                content=item.content,
                source="odaily",
                source_url=item.source_url,
                published_at=parse_datetime(item.published_at),
                status="published",
                metadata=item.metadata,
            )
            for item in items
            if item.source == "odaily"
        ]
        if odaily_documents:
            self._search_cache.upsert_documents(odaily_documents)


@contextmanager
def _event_assignment_deadline(timeout_seconds: int) -> Iterator[None]:
    if not hasattr(signal, "SIGALRM"):
        yield
        return

    def _raise_timeout(signum: int, frame: FrameType | None) -> None:
        raise EventAssignmentTimeout(f"event aggregation exceeded {timeout_seconds}s")

    previous_handler = signal.getsignal(signal.SIGALRM)
    previous_timer = signal.getitimer(signal.ITIMER_REAL)
    signal.signal(signal.SIGALRM, _raise_timeout)
    signal.setitimer(signal.ITIMER_REAL, timeout_seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
        if previous_timer[0] > 0:
            signal.setitimer(signal.ITIMER_REAL, previous_timer[0], previous_timer[1])


def _search_cache_path_for_repository(repository) -> Any:
    paths = get_paths()
    if type(repository).__name__.startswith("SQLite"):
        return paths.searcher_cache_path
    return paths.processed_dir / "searcher" / f"test-competitor-searcher-{uuid4().hex}.sqlite"
