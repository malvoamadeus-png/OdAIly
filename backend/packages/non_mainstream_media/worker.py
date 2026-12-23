from __future__ import annotations

import os
import random
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from packages.common.config import load_x_processing_settings
from packages.common.freshness import DEFAULT_PROCESSING_FRESHNESS_WINDOW_SECONDS, evaluate_source_freshness
from packages.common.heartbeat import HeartbeatThrottle
from packages.common.proxy_pool import ProxyPool, get_default_proxy_pool
from packages.common.source_exclusions import (
    SourceExclusionMatcher,
    media_source_exclusion_scopes,
)
from packages.equity_jury import (
    EquityAliasMatcher,
    detect_equity_wire_spam,
    get_jury_mode,
    get_jury_threshold,
    score_remote as score_equity_jury,
)
from packages.local_classifier import (
    decide_mixed_crypto,
    get_mode as get_local_classifier_mode,
    predict_remote as predict_local_classifier,
)
from packages.local_pipeline.client import EQUITY_FAST_LANE, LocalPipelineClient
from .classifier import MixedSourceClassifier, build_mixed_source_classifier
from . import public_text
from .fetcher import (
    fetch_html,
    ROUTED_MEDIA_SITES,
    fetch_article,
    fetch_discovered_pages,
    get_last_proxy_used_in_context,
    get_site_registry,
    merge_discovery_pages,
    normalize_url,
    proxy_pool_context,
)
from .models import (
    DiscoveredPage,
    NonMainstreamMediaSettings,
    NonMainstreamMediaSource,
    ParsedArticle,
    SOURCE_GROUP_MIXED_SOURCE,
    SiteDefinition,
    SourceRunStats,
)
from .tradingview_wire_sse import TradingViewWireSSEListener, resolve_official_wire_url
from .repository import (
    NonMainstreamMediaRepository,
    alert_only_task_source,
    alert_only_task_source_for_target,
    utc_now,
    write_flow_task_source,
    write_flow_task_source_for_target,
)


WIRE_SITE_KEYS = frozenset({
    "business_wire",
    "globenewswire",
    "prnewswire_apac",
    "prnewswire_global",
})
_URL_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
_WIRE_TITLE_NORM_RE = re.compile(r"[\W_]+")


def wire_dedup_family(site_key: str) -> str:
    if site_key in {"prnewswire_apac", "prnewswire_global"}:
        return "prnewswire"
    return site_key


def wire_dedup_db_site_key(site_key: str, known_site_keys: set[str] | None = None) -> str:
    if site_key in {"prnewswire_apac", "prnewswire_global"}:
        if known_site_keys is None or "prnewswire_apac" in known_site_keys:
            return "prnewswire_apac"
    return site_key


def wire_title_fingerprint(
    site_key: str,
    title: str | None,
    *,
    published_at: datetime | None = None,
    detail_url: str | None = None,
) -> str | None:
    norm = _WIRE_TITLE_NORM_RE.sub("", (title or "").casefold())[:96]
    if len(norm) < 8:
        return None
    if published_at is not None:
        date_str = published_at.strftime("%Y-%m-%d")
    else:
        match = _URL_DATE_RE.search(detail_url or "")
        date_str = match.group(1) if match else utc_now().strftime("%Y-%m-%d")
    return f"wire_title:{wire_dedup_family(site_key)}:{date_str}:{norm}"


def next_wire_poll_delay_seconds(interval_seconds: float, *, now_epoch: float | None = None) -> float:
    if interval_seconds < 3:
        return max(0.01, float(interval_seconds))
    pulses = (3, 8, 15, 25, 35, 45, 55) if interval_seconds <= 10 else (4, 12, 24, 36, 48)
    sec_in_min = (time.time() if now_epoch is None else now_epoch) % 60.0
    delay: float | None = None
    for pulse in pulses:
        candidate = pulse - sec_in_min
        if candidate >= 3.0:
            delay = candidate
            break
    if delay is None:
        delay = pulses[0] + 60.0 - sec_in_min
    return min(delay, float(interval_seconds))


def _env_flag_enabled(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _get_local_mixed_source_mode() -> str:
    if (os.getenv("ODAILY_LOCAL_MIXED_SOURCE_MODE") or "").strip():
        return get_local_classifier_mode("ODAILY_LOCAL_MIXED_SOURCE_MODE")
    if (os.getenv("ODAILY_LOCAL_CLASSIFIER_URL") or "").strip():
        return "local"
    return "off"


def _get_local_mixed_verify_crypto_llm() -> bool:
    return _env_flag_enabled("ODAILY_LOCAL_MIXED_VERIFY_CRYPTO_LLM", True)


def _get_official_url_mode() -> str:
    """How TradingView wire stories get their official PR Newswire / Business Wire URL.

    deferred (default): save immediately with the TradingView URL and resolve in the background.
    sync: resolve before saving (blocks the fast lane for several seconds).
    off: never resolve.
    """
    raw = (os.getenv("ODAILY_WIRE_OFFICIAL_URL_MODE") or "").strip().lower()
    return raw if raw in {"deferred", "sync", "off"} else "deferred"


def _get_official_url_retry_delays() -> tuple[float, ...]:
    raw = (os.getenv("ODAILY_WIRE_OFFICIAL_URL_RETRY_SECONDS") or "").strip()
    if not raw:
        return (20.0, 45.0, 90.0, 180.0)
    delays: list[float] = []
    for part in raw.split(","):
        try:
            delays.append(max(0.0, float(part.strip())))
        except ValueError:
            continue
    return tuple(sorted(delays)) or (20.0, 45.0, 90.0, 180.0)


def _get_local_mixed_crypto_threshold() -> float:
    raw = (os.getenv("ODAILY_LOCAL_MIXED_CRYPTO_THRESHOLD") or "").strip()
    if not raw:
        return 0.55
    try:
        value = float(raw)
    except ValueError:
        return 0.55
    return max(0.05, min(0.95, value))


@dataclass(slots=True)
class WorkerSnapshot:
    settings: NonMainstreamMediaSettings
    sources: list[NonMainstreamMediaSource]


class NonMainstreamMediaWorker:
    def __init__(
        self,
        *,
        repository: NonMainstreamMediaRepository,
        site_registry: dict[str, SiteDefinition] | None = None,
        config_reload_interval_seconds: float = 300.0,
        request_timeout_seconds: float = 20.0,
        max_attempts: int = 3,
        backoff_seconds: float = 1.0,
        pipeline_client: LocalPipelineClient | None = None,
        mixed_classifier: MixedSourceClassifier | None = None,
        exclusion_matcher: SourceExclusionMatcher | None = None,
        proxy_pool: ProxyPool | None = None,
        enable_tv_sse: bool | None = None,
    ) -> None:
        self.repository = repository
        self.site_registry = site_registry or get_site_registry()
        self.config_reload_interval_seconds = max(30.0, float(config_reload_interval_seconds))
        self.request_timeout_seconds = request_timeout_seconds
        self.max_attempts = max_attempts
        self.backoff_seconds = backoff_seconds
        self.pipeline_client = pipeline_client
        self.mixed_classifier = mixed_classifier
        self.exclusion_matcher = exclusion_matcher
        self.proxy_pool = proxy_pool if proxy_pool is not None else get_default_proxy_pool()
        self.enable_tv_sse = _env_flag_enabled("ODAILY_WIRE_TV_SSE_ENABLED", True) if enable_tv_sse is None else bool(enable_tv_sse)
        self.processing_freshness_window_seconds = DEFAULT_PROCESSING_FRESHNESS_WINDOW_SECONDS
        self._equity_matcher: EquityAliasMatcher | None = None
        self._equity_matcher_lock = threading.Lock()
        self.worker_id = f"non_mainstream_media-{os.getpid()}"
        self._stop_event = threading.Event()
        self._config_changed = threading.Event()
        self._wake_event = threading.Event()
        self._next_due: dict[str, float] = {}
        self._pending_pages: dict[str, dict[str, tuple[DiscoveredPage, float]]] = {}
        self._snapshot = WorkerSnapshot(NonMainstreamMediaSettings(), [])
        self._last_snapshot_loaded_monotonic: float | None = None
        self._wire_dedup_lock = threading.Lock()
        self._wire_inflight_keys: set[str] = set()
        self._tv_sse_listener: TradingViewWireSSEListener | None = None
        self._tv_sse_thread: threading.Thread | None = None
        self.official_url_retry_delays = _get_official_url_retry_delays()
        self._official_url_executor: ThreadPoolExecutor | None = None
        self._official_url_lock = threading.Lock()
        self._heartbeat = HeartbeatThrottle(
            component="non_mainstream_media",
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
        self._heartbeat_lock = threading.Lock()
        self._mixed_classifier_init_error: str | None = None
        try:
            settings = load_x_processing_settings()
            self.processing_freshness_window_seconds = settings.processing_freshness_window_seconds
            if self.mixed_classifier is None and settings.openai_api_key:
                self.mixed_classifier = build_mixed_source_classifier(settings)
        except Exception as exc:
            self._mixed_classifier_init_error = str(exc)

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        listener = self._tv_sse_listener
        if listener is not None:
            listener.close()
        with self._official_url_lock:
            executor = self._official_url_executor
            self._official_url_executor = None
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)

    def request_config_reload(self) -> None:
        self._signal_config_changed()

    def _signal_config_changed(self) -> None:
        self._config_changed.set()
        self._wake_event.set()

    def load_snapshot(self) -> WorkerSnapshot:
        self.repository.sync_sources(list(self.site_registry.values()))
        settings = self.repository.get_settings()
        sources = self.repository.list_sources(include_disabled=False)
        self._snapshot = WorkerSnapshot(settings=settings, sources=sources)
        self._last_snapshot_loaded_monotonic = time.monotonic()
        known = {source.site_key for source in sources}
        for site_key in list(self._next_due):
            if site_key not in known:
                del self._next_due[site_key]
        now = time.monotonic()
        for source in sources:
            self._next_due.setdefault(source.site_key, now + random.uniform(0, settings.jitter_seconds))
        return self._snapshot

    def run_once(self) -> list[SourceRunStats]:
        try:
            snapshot = self.load_snapshot()
            with ThreadPoolExecutor(max_workers=max(1, len(snapshot.sources)), thread_name_prefix="media-source") as pool:
                stats = list(pool.map(self._process_source_with_heartbeat, snapshot.sources))
            self._record_heartbeat(stats=stats, source_count=len(snapshot.sources))
            return stats
        except Exception as exc:
            self._record_heartbeat(stats=[], source_count=0, success=False, error=str(exc))
            raise

    def run_forever(self) -> None:
        snapshot = self.load_snapshot()
        print(
            "[odaily] non-mainstream media worker started. "
            f"sources={len(snapshot.sources)} interval={snapshot.settings.global_interval_seconds}s "
            f"config_reload_interval={int(self.config_reload_interval_seconds)}s "
            f"tv_sse={self.enable_tv_sse}"
        )
        if self.enable_tv_sse and (WIRE_SITE_KEYS & set(self.site_registry)):
            self._tv_sse_listener = TradingViewWireSSEListener(
                on_article=self._on_tv_sse_article,
                stop_event=self._stop_event,
                prn_target_site_key_getter=self._resolve_prn_fast_site_key,
            )
            self._tv_sse_thread = threading.Thread(
                target=self._tv_sse_listener.run_forever,
                name="tv-wire-sse",
                daemon=True,
            )
            self._tv_sse_thread.start()
        try:
            with ThreadPoolExecutor(max_workers=max(1, len(self.site_registry), len(snapshot.sources)), thread_name_prefix="media-source") as pool:
                self._run_scheduled(snapshot, pool)
        finally:
            self.stop()

    def _resolve_prn_fast_site_key(self) -> str:
        enabled_keys = {source.site_key for source in self._snapshot.sources}
        if "prnewswire_global" in enabled_keys:
            return "prnewswire_global"
        return "prnewswire_apac"

    def _on_tv_sse_article(self, site_key: str, article: ParsedArticle) -> None:
        self.ingest_fast_wire_article(site_key, article)

    def _source_by_site_key(self, site_key: str) -> NonMainstreamMediaSource | None:
        sources = {source.site_key: source for source in self._snapshot.sources}
        if site_key in sources:
            return sources[site_key]
        if site_key == "prnewswire_global" and "prnewswire_apac" in sources:
            return sources["prnewswire_apac"]
        return None

    def _wire_dedup_source(self, source: NonMainstreamMediaSource) -> NonMainstreamMediaSource:
        sources = {item.site_key: item for item in self._snapshot.sources}
        known = set(sources) | set(self.site_registry)
        dedup_key = wire_dedup_db_site_key(source.site_key, known)
        if dedup_key == source.site_key:
            return source
        if dedup_key in sources:
            return sources[dedup_key]
        return replace(source, site_key=dedup_key)

    def _claim_wire_keys(self, keys: list[str]) -> bool:
        unique_keys = [key for key in dict.fromkeys(keys) if key]
        if not unique_keys:
            return True
        with self._wire_dedup_lock:
            if any(key in self._wire_inflight_keys for key in unique_keys):
                return False
            self._wire_inflight_keys.update(unique_keys)
            return True

    def _release_wire_keys(self, keys: list[str]) -> None:
        unique_keys = [key for key in dict.fromkeys(keys) if key]
        if not unique_keys:
            return
        with self._wire_dedup_lock:
            for key in unique_keys:
                self._wire_inflight_keys.discard(key)

    def ingest_fast_wire_article(self, site_key: str, article: ParsedArticle) -> str:
        ingest_started_at = time.monotonic()
        source = self._source_by_site_key(site_key)
        if source is None or source.seeded_at is None:
            return "disabled"
        if not evaluate_source_freshness(article.published_at, window_seconds=self.processing_freshness_window_seconds).is_fresh:
            return "stale"
        dedup_source = self._wire_dedup_source(source)
        fp = wire_title_fingerprint(
            source.site_key,
            article.title,
            published_at=article.published_at,
            detail_url=article.canonical_url,
        )
        claim_keys = [f"url:{source.site_key}:{article.canonical_url}"]
        if fp:
            claim_keys.append(f"fp:{dedup_source.site_key}:{fp}")
        if not self._claim_wire_keys(claim_keys):
            return "duplicate"
        try:
            with self._wire_dedup_lock:
                if article.canonical_url not in self.repository.unseen_source_item_ids(source.site_key, [article.canonical_url]):
                    return "duplicate"
                if fp and fp not in self.repository.unseen_source_item_ids(dedup_source.site_key, [fp]):
                    return "duplicate"
            status, error, _counts = self._process_write_flow_article(source, article)
            lag_seconds = (
                round((utc_now() - article.published_at).total_seconds(), 1)
                if article.published_at is not None
                else None
            )
            print(
                "[odaily] tv-wire-sse "
                f"site={source.site_key} status={status} lag_seconds={lag_seconds} "
                f"fetch_seconds={article.metadata.get('capture_elapsed_seconds', '-')} "
                f"process_seconds={round(time.monotonic() - ingest_started_at, 3)} "
                f"story_id={article.metadata.get('tv_story_id', '-')} "
                f"error={error or '-'} title={article.title[:70]}"
            )
            return status
        finally:
            self._release_wire_keys(claim_keys)

    def _run_scheduled(self, snapshot: WorkerSnapshot, pool: ThreadPoolExecutor) -> None:
        active: dict[Future[SourceRunStats], NonMainstreamMediaSource] = {}
        latest: dict[str, SourceRunStats] = {}
        last_heartbeat_at = 0.0
        while not self._stop_event.is_set():
            self._wake_event.clear()
            now = time.monotonic()
            completed = False
            if self._config_changed.is_set() or self._snapshot_reload_due(now):
                self._config_changed.clear()
                snapshot = self.load_snapshot()
                print(f"[odaily] non-mainstream media config loaded. sources={len(snapshot.sources)}")
            enabled = {source.site_key: source for source in snapshot.sources}
            for future in list(active):
                if not future.done():
                    continue
                active.pop(future)
                item = future.result()
                completed = True
                key = item.source.site_key
                if key in enabled:
                    latest[key] = item
                    interval = source_interval_seconds(enabled[key], snapshot.settings)
                    if key in WIRE_SITE_KEYS:
                        delay = next_wire_poll_delay_seconds(interval)
                    else:
                        delay = interval + random.uniform(0, snapshot.settings.jitter_seconds)
                    self._next_due[key] = time.monotonic() + delay
                    if item.seeded_count:
                        snapshot.sources = [replace(source, seeded_at=utc_now()) if source.site_key == key and source.seeded_at is None else source for source in snapshot.sources]
                print(
                    "[odaily] non-mainstream media "
                    f"site={key} status={item.status} "
                    f"candidates={item.candidate_count} seeded={item.seeded_count} "
                    f"new={item.new_count} saved={item.saved_count} "
                    f"elapsed_seconds={item.metadata.get('elapsed_seconds', '-')} error={item.error or '-'}"
                )
            running = {source.site_key for source in active.values()}
            due_sources = [source for source in snapshot.sources if source.site_key not in running and self._next_due.get(source.site_key, 0) <= now]
            for source in due_sources:
                self._next_due[source.site_key] = float("inf")
                future = pool.submit(self._process_source_with_heartbeat, source)
                active[future] = source
                future.add_done_callback(lambda _: self._wake_event.set())
            if completed or now - last_heartbeat_at >= 60.0:
                self._record_heartbeat(stats=[item for key, item in latest.items() if key in enabled], source_count=len(snapshot.sources))
                last_heartbeat_at = now
            if not self._stop_event.is_set():
                self._wake_event.wait(self._sleep_seconds(snapshot))

    def _sleep_seconds(self, snapshot: WorkerSnapshot) -> float:
        now = time.monotonic()
        reload_due = self._seconds_until_snapshot_reload(now)
        if not snapshot.sources:
            return max(0.5, min(60.0, reload_due))
        next_due = min(self._next_due.get(source.site_key, now + 5.0) for source in snapshot.sources)
        return max(0.5, min(60.0, next_due - now, reload_due))

    def _snapshot_reload_due(self, now: float) -> bool:
        return self._seconds_until_snapshot_reload(now) <= 0.0

    def _seconds_until_snapshot_reload(self, now: float) -> float:
        if self._last_snapshot_loaded_monotonic is None:
            return 0.0
        deadline = self._last_snapshot_loaded_monotonic + self.config_reload_interval_seconds
        return deadline - now

    def _process_source_with_heartbeat(self, source: NonMainstreamMediaSource) -> SourceRunStats:
        started_at = time.monotonic()
        self._record_processing_heartbeat(source=source, processed_items=0)
        try:
            stats = self.process_source(source)
        except Exception as exc:
            stats = SourceRunStats(source=source, status="fetch_failed", error=str(exc))
        self._record_processing_heartbeat(source=source, processed_items=stats.candidate_count)
        return replace(stats, metadata={**stats.metadata, "elapsed_seconds": round(time.monotonic() - started_at, 3)})

    def process_source(self, source: NonMainstreamMediaSource) -> SourceRunStats:
        started_at = utc_now()
        if source.site_key in ROUTED_MEDIA_SITES:
            try:
                stats = self._process_source_inner(source)
            except Exception as exc:
                stats = SourceRunStats(source=source, status="fetch_failed", error=str(exc))
            stats = replace(stats, proxy_enabled=False, proxy_recovered=None, proxy_used=None)
        elif source.proxy_enabled and self.proxy_pool is not None:
            with proxy_pool_context(self.proxy_pool, enabled=True):
                try:
                    inner = self._process_source_inner(source)
                    proxy_used = get_last_proxy_used_in_context()
                    stats = replace(
                        inner,
                        proxy_enabled=True,
                        proxy_recovered=(inner.status == "success"),
                        proxy_used=proxy_used,
                    )
                except Exception as exc:
                    stats = SourceRunStats(
                        source=source,
                        status="fetch_failed",
                        error=str(exc),
                        proxy_enabled=True,
                        proxy_recovered=False,
                        proxy_used=get_last_proxy_used_in_context(),
                    )
        else:
            direct_error: str | None = None
            try:
                inner = self._process_source_inner(source)
                if inner.status != "fetch_failed":
                    stats = replace(inner, proxy_enabled=False, proxy_recovered=None, proxy_used=None)
                else:
                    direct_error = inner.error or "fetch_failed"
                    stats = inner
            except Exception as exc:
                direct_error = str(exc)
                stats = SourceRunStats(source=source, status="fetch_failed", error=direct_error)

            if direct_error is not None and self.proxy_pool is not None:
                with proxy_pool_context(self.proxy_pool, enabled=True):
                    try:
                        proxy_inner = self._process_source_inner(source)
                        proxy_used = get_last_proxy_used_in_context()
                        if proxy_inner.status == "success":
                            stats = replace(
                                proxy_inner,
                                proxy_enabled=True,
                                proxy_recovered=True,
                                proxy_used=proxy_used,
                            )
                        else:
                            stats = replace(
                                proxy_inner,
                                error=f"{direct_error} | proxy_retry: {proxy_inner.error or proxy_inner.status}",
                                proxy_enabled=True,
                                proxy_recovered=False,
                                proxy_used=proxy_used,
                            )
                    except Exception as proxy_exc:
                        stats = SourceRunStats(
                            source=source,
                            status="fetch_failed",
                            error=f"{direct_error} | proxy_retry: {proxy_exc}",
                            proxy_enabled=True,
                            proxy_recovered=False,
                            proxy_used=get_last_proxy_used_in_context(),
                        )
        finished_at = utc_now()
        self.repository.record_source_run(stats, started_at=started_at, finished_at=finished_at)
        if self.proxy_pool is not None and stats.proxy_enabled:
            try:
                self.repository.record_proxy_pool_status(self.proxy_pool.get_status())
            except Exception:
                pass
        return stats

    def _process_source_inner(self, source: NonMainstreamMediaSource) -> SourceRunStats:
        site = self.site_registry.get(source.site_key)
        if site is None:
            return SourceRunStats(source=source, status="unsupported_method", error=f"site not registered: {source.site_key}")
        if site.capture_method != "html_request":
            return SourceRunStats(
                source=source,
                status="unsupported_method",
                error=f"unsupported capture_method: {site.capture_method}",
            )
        pending = self._pending_pages.get(source.site_key, {})
        pending = {key: entry for key, entry in pending.items() if entry[1] > time.monotonic()}
        discovery_error = None
        try:
            pages = fetch_discovered_pages(
                site,
                timeout_seconds=self.request_timeout_seconds,
                max_attempts=self.max_attempts,
                backoff_seconds=self.backoff_seconds,
            )
        except Exception as exc:
            if source.site_key not in ROUTED_MEDIA_SITES or not pending:
                raise
            pages = []
            discovery_error = str(exc)
        if source.site_key in ROUTED_MEDIA_SITES:
            pages = merge_discovery_pages(pages, [entry[0] for entry in pending.values()])
            self._pending_pages[source.site_key] = pending
        if not pages:
            if source.site_key == "forbes_digital_assets":
                return SourceRunStats(source=source, status="success")
            return SourceRunStats(source=source, status="parse_empty", error="no detail pages discovered")
        discovered_ids = [page.source_item_id for page in pages]
        if source.seeded_at is None:
            self.repository.mark_source_seeded(source, discovered_ids)
            return SourceRunStats(
                source=source,
                status="success",
                candidate_count=len(pages),
                seeded_count=len(discovered_ids),
                metadata={"first_seen_seed": True},
            )
        if site.pipeline_mode == "alert_only":
            return self._save_alert_only_tasks(source, pages)
        unseen = self.repository.unseen_source_item_ids(source.site_key, discovered_ids)
        new_count = 0
        saved_count = 0
        lookup = public_text.PublicTextLookup(fetch_html, self.request_timeout_seconds) if source.site_key in public_text.SITES else None
        fallback_pages = []
        detail_errors: dict[str, str] = {}
        classified_counts = {
            "classified_crypto": 0,
            "classified_ai": 0,
            "classified_discard": 0,
        }
        if source.site_key in WIRE_SITE_KEYS:
            dedup_source = self._wire_dedup_source(source)
            candidate_pages: list[DiscoveredPage] = []
            page_fps: dict[str, str | None] = {}
            for page in pages:
                if page.source_item_id not in unseen:
                    continue
                if page.published_at is not None and not evaluate_source_freshness(page.published_at, window_seconds=self.processing_freshness_window_seconds).is_fresh:
                    continue
                if self._is_excluded(source, title_texts=[page.title], body_texts=[page.excerpt]):
                    with self._wire_dedup_lock:
                        self.repository.mark_seen(source, page.source_item_id, seeded=False)
                    continue
                page_fps[page.source_item_id] = wire_title_fingerprint(
                    source.site_key,
                    page.title,
                    published_at=page.published_at,
                    detail_url=page.detail_url,
                )
                candidate_pages.append(page)
            fps = [fp for fp in page_fps.values() if fp]
            unseen_fps = (
                self.repository.unseen_source_item_ids(dedup_source.site_key, fps)
                if fps
                else set()
            )
            pages_to_process: list[DiscoveredPage] = []
            for page in candidate_pages:
                fp = page_fps[page.source_item_id]
                if fp and fp not in unseen_fps:
                    with self._wire_dedup_lock:
                        self.repository.mark_seen(source, page.source_item_id, seeded=False)
                    continue
                pages_to_process.append(page)

            def _run_wire_page(page: DiscoveredPage) -> tuple[str, str, str | None, dict[str, int]]:
                try:
                    article = fetch_article(
                        site,
                        page,
                        timeout_seconds=self.request_timeout_seconds,
                        max_attempts=self.max_attempts,
                        backoff_seconds=self.backoff_seconds,
                    )
                except Exception as exc:
                    return page.detail_url, "error", str(exc), {}
                art_fp = wire_title_fingerprint(
                    source.site_key,
                    article.title,
                    published_at=article.published_at,
                    detail_url=article.canonical_url,
                )
                page_fp = page_fps.get(page.source_item_id)
                claim_keys = [f"url:{source.site_key}:{article.canonical_url}"]
                if page.source_item_id != article.canonical_url:
                    claim_keys.append(f"url:{source.site_key}:{page.source_item_id}")
                if art_fp:
                    claim_keys.append(f"fp:{dedup_source.site_key}:{art_fp}")
                if page_fp and page_fp != art_fp:
                    claim_keys.append(f"fp:{dedup_source.site_key}:{page_fp}")
                if not self._claim_wire_keys(claim_keys):
                    return page.detail_url, "duplicate", None, {}
                try:
                    status, err, counts = self._process_write_flow_article(
                        source,
                        article,
                        page_source_item_id=page.source_item_id,
                    )
                    return page.detail_url, status, err, counts
                finally:
                    self._release_wire_keys(claim_keys)

            if pages_to_process:
                max_workers = min(6, len(pages_to_process))
                with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix=f"wire-{source.site_key}") as pool:
                    results = list(pool.map(_run_wire_page, pages_to_process))
                for detail_url, status, err, counts in results:
                    for key, delta in counts.items():
                        classified_counts[key] = classified_counts.get(key, 0) + delta
                    if status == "saved":
                        new_count += 1
                        saved_count += 1
                    elif status in {"discard", "duplicate_new"}:
                        new_count += 1
                    elif status == "error" and err:
                        detail_errors[detail_url] = err
                self._record_processing_heartbeat(source=source, processed_items=new_count + len(detail_errors))
        else:
            for page in pages:
                self._record_processing_heartbeat(source=source, processed_items=new_count + len(detail_errors))
                if page.source_item_id not in unseen:
                    continue
                if source.site_key in ROUTED_MEDIA_SITES and page.published_at is not None and not evaluate_source_freshness(page.published_at, window_seconds=self.processing_freshness_window_seconds).is_fresh:
                    continue
                if self._is_excluded(source, title_texts=[page.title], body_texts=[page.excerpt]):
                    self.repository.mark_seen(source, page.source_item_id, seeded=False)
                    continue
                try:
                    if lookup:
                        if source.site_key == "fortune_crypto" and public_text.old_fortune_url(page.detail_url):
                            self.repository.mark_seen(source, page.source_item_id, seeded=False)
                            continue
                        article = lookup.lookup(source.site_key, page)
                        if article is None:
                            fallback_pages.append(page)
                            continue
                        if not evaluate_source_freshness(article.published_at, window_seconds=self.processing_freshness_window_seconds).is_fresh:
                            self.repository.mark_seen(source, page.source_item_id, seeded=False)
                            continue
                    else:
                        article = fetch_article(
                            site,
                            page,
                            timeout_seconds=self.request_timeout_seconds,
                            max_attempts=self.max_attempts,
                            backoff_seconds=self.backoff_seconds,
                        )
                except Exception as exc:
                    detail_errors[page.detail_url] = str(exc)
                    continue
                status, err, counts = self._process_write_flow_article(
                    source,
                    article,
                    page_source_item_id=page.source_item_id,
                )
                for key, delta in counts.items():
                    classified_counts[key] = classified_counts.get(key, 0) + delta
                if status == "saved":
                    new_count += 1
                    saved_count += 1
                elif status in {"discard", "duplicate_new"}:
                    new_count += 1
                elif status == "error" and err:
                    detail_errors[page.detail_url] = err
        if source.site_key in ROUTED_MEDIA_SITES:
            now = time.monotonic()
            self._pending_pages[source.site_key] = {
                page.source_item_id: (page, pending.get(page.source_item_id, (page, now + self.processing_freshness_window_seconds))[1])
                for page in pages if page.detail_url in detail_errors or page.source_item_id in detail_errors
            }
        if fallback_pages:
            alerts = self._save_alert_only_tasks(replace(source, pipeline_mode="alert_only"), fallback_pages)
            new_count += alerts.new_count
            saved_count += alerts.saved_count
            detail_errors.update(alerts.metadata["item_errors"])
        status = "fetch_failed" if discovery_error else "parse_failed" if detail_errors else "success"
        error = "; ".join(part for part in (discovery_error, f"{len(detail_errors)} detail page(s) failed" if detail_errors else None) if part)
        return SourceRunStats(
            source=source,
            status=status,
            candidate_count=len(pages),
            new_count=new_count,
            saved_count=saved_count,
            error=error or None,
            metadata={
                "detail_errors": detail_errors,
                **({"alert_fallback_count": len(fallback_pages), "lookup_errors": lookup.errors} if lookup else {}),
                **(classified_counts if source.source_group == SOURCE_GROUP_MIXED_SOURCE else {}),
            },
        )

    def _classify_mixed_crypto_local(
        self,
        source: NonMainstreamMediaSource,
        *,
        title: str,
        content: str,
        url: str,
    ) -> tuple[bool, str, str, dict[str, Any]] | None:
        mode = _get_local_mixed_source_mode()
        if mode == "off":
            return None
        threshold = _get_local_mixed_crypto_threshold()
        prediction = predict_local_classifier(
            "alert_domain",
            {
                "title": title or "",
                "content": (content or "")[:800],
                "site_key": source.site_key,
                "site_display_name": source.display_name,
                "source": "external_media_alert",
                "source_url": url or "",
            },
        )
        if prediction is None:
            return None
        decision = decide_mixed_crypto(prediction, mode=mode, crypto_threshold=threshold)
        if decision is None:
            return None
        is_crypto, reason = decision
        return (
            is_crypto,
            reason,
            f"local-kd:{prediction.get('model_version')}:alert_domain",
            {
                "mode": mode,
                "threshold": threshold,
                "probs": prediction.get("probs"),
                "latency_ms": prediction.get("latency_ms"),
            },
        )

    def _mark_wire_fingerprint_seen(self, source: NonMainstreamMediaSource, article: ParsedArticle) -> None:
        if source.site_key not in WIRE_SITE_KEYS:
            return
        fp = wire_title_fingerprint(
            source.site_key,
            article.title,
            published_at=article.published_at,
            detail_url=article.canonical_url,
        )
        if not fp:
            return
        dedup_source = self._wire_dedup_source(source)
        self.repository.mark_seen(dedup_source, fp, seeded=False)

    def _process_write_flow_article(
        self,
        source: NonMainstreamMediaSource,
        article: ParsedArticle,
        *,
        page_source_item_id: str | None = None,
    ) -> tuple[str, str | None, dict[str, int]]:
        counts: dict[str, int] = {}
        is_wire = source.site_key in WIRE_SITE_KEYS
        original_tv_url: str | None = None

        def _mark_seen_item(item_id: str, *, include_fp: bool = False) -> bool:
            if is_wire:
                with self._wire_dedup_lock:
                    inserted = self.repository.mark_seen(source, item_id, seeded=False)
                    if page_source_item_id and page_source_item_id != item_id:
                        self.repository.mark_seen(source, page_source_item_id, seeded=False)
                    if original_tv_url and original_tv_url != item_id:
                        self.repository.mark_seen(source, original_tv_url, seeded=False)
                    if include_fp:
                        self._mark_wire_fingerprint_seen(source, article)
                    return inserted
            return self.repository.mark_seen(source, item_id, seeded=False)

        if self._is_excluded(source, title_texts=[article.title], body_texts=[article.excerpt, article.content]):
            _mark_seen_item(article.canonical_url, include_fp=True)
            return "excluded", None, counts

        if is_wire:
            fp = wire_title_fingerprint(
                source.site_key,
                article.title,
                published_at=article.published_at,
                detail_url=article.canonical_url,
            )
            if fp:
                dedup_source = self._wire_dedup_source(source)
                with self._wire_dedup_lock:
                    if fp not in self.repository.unseen_source_item_ids(dedup_source.site_key, [fp]):
                        self.repository.mark_seen(source, article.canonical_url, seeded=False)
                        if page_source_item_id and page_source_item_id != article.canonical_url:
                            self.repository.mark_seen(source, page_source_item_id, seeded=False)
                        return "duplicate", None, counts

        classified_target = None
        if source.source_group == SOURCE_GROUP_MIXED_SOURCE:
            jury_mode = get_jury_mode()
            body_head = (article.excerpt or "").strip()
            if not body_head:
                paras = [p.strip() for p in (article.content or "").split("\n") if p.strip()]
                body_head = paras[0] if paras else ""
                if len(body_head) < 80 and len(paras) > 1:
                    body_head = f"{body_head} {paras[1]}"
            body_head = body_head[:700]
            if jury_mode == "active":
                # Strict 2-branch routing for all mixed_source write_flow sites:
                #   0) Law-firm class-action spam filter runs first (zero-cost regex, protects Crypto too).
                #   1) Crypto (local alert_domain) -> optional LLM verification of local positives only
                #      (keeps the < 0.55 US-equity fast lane free of LLM latency) -> normal Crypto write_flow.
                #   2) Other (local non-Crypto or LLM-rejected local positive) -> 146-equity match ->
                #      unmatched directly discarded; matched -> 3-model equity jury -> passed direct publish, else discarded.
                with self._equity_matcher_lock:
                    if self._equity_matcher is None:
                        self._equity_matcher = EquityAliasMatcher.from_file()
                    equity_matcher = self._equity_matcher
                match_res = equity_matcher.match(article.title, body_head)
                wire_spam_reason = (
                    None
                    if match_res.is_spam
                    else detect_equity_wire_spam(
                        url=article.canonical_url,
                        content=article.content,
                        site_key=source.site_key,
                    )
                )
                if match_res.is_spam or wire_spam_reason is not None:
                    counts["equity_jury_spam_discard"] = counts.get("equity_jury_spam_discard", 0) + 1
                    counts["classified_discard"] = counts.get("classified_discard", 0) + 1
                    inserted = _mark_seen_item(article.canonical_url, include_fp=True)
                    return ("discard" if inserted else "duplicate"), None, counts

                local_mode = _get_local_mixed_source_mode()
                local_meta: dict[str, Any] | None = None
                is_crypto = False
                crypto_reason = ""
                crypto_model_name = ""
                crypto_input_mode = "fulltext"
                if local_mode != "off":
                    local_crypto = self._classify_mixed_crypto_local(
                        source,
                        title=article.title,
                        content=body_head or article.content,
                        url=article.canonical_url,
                    )
                    if local_crypto is None:
                        if local_mode == "cascade" and self.mixed_classifier is not None:
                            try:
                                classification = self.mixed_classifier.classify_fulltext(
                                    site_display_name=source.display_name,
                                    title=article.title,
                                    content=article.content,
                                    metadata={
                                        **article.metadata,
                                        "categories": article.categories,
                                        "tags": article.tags,
                                        "author_names": article.author_names,
                                    },
                                )
                            except Exception as exc:
                                return "error", f"mixed classification failed: {exc}", counts
                            is_crypto = classification.target == "crypto"
                            crypto_reason = classification.reason or ""
                            crypto_model_name = self.mixed_classifier.model
                        else:
                            return "error", "local alert_domain classifier unavailable", counts
                    else:
                        is_crypto, crypto_reason, crypto_model_name, local_meta = local_crypto
                        crypto_input_mode = f"local_kd_{local_meta['mode']}"
                        counts["local_mixed_classified"] = counts.get("local_mixed_classified", 0) + 1
                        article.metadata["local_mixed_classifier"] = local_meta
                        if is_crypto and _get_local_mixed_verify_crypto_llm():
                            if self.mixed_classifier is None:
                                return "error", (self._mixed_classifier_init_error or "mixed source classifier unavailable"), counts
                            try:
                                verification = self.mixed_classifier.classify_fulltext(
                                    site_display_name=source.display_name,
                                    title=article.title,
                                    content=article.content,
                                    metadata={
                                        **article.metadata,
                                        "categories": article.categories,
                                        "tags": article.tags,
                                        "author_names": article.author_names,
                                    },
                                )
                            except Exception as exc:
                                return "error", f"mixed crypto verification failed: {exc}", counts
                            counts["local_mixed_crypto_llm_verified"] = counts.get("local_mixed_crypto_llm_verified", 0) + 1
                            article.metadata["mixed_crypto_llm_verify"] = {
                                "model": self.mixed_classifier.model,
                                "target": verification.target,
                                "reason": verification.reason,
                            }
                            if verification.target == "crypto":
                                crypto_model_name = self.mixed_classifier.model
                                crypto_input_mode = f"local_kd_{local_meta['mode']}_llm_verified"
                                crypto_reason = (
                                    f"local_kd crypto verified by {self.mixed_classifier.model}: "
                                    f"{verification.reason or ''}"
                                ).strip()
                            else:
                                is_crypto = False
                                counts["local_mixed_crypto_llm_rejected"] = counts.get("local_mixed_crypto_llm_rejected", 0) + 1
                else:
                    if self.mixed_classifier is None:
                        return "error", (self._mixed_classifier_init_error or "mixed source classifier unavailable"), counts
                    try:
                        classification = self.mixed_classifier.classify_fulltext(
                            site_display_name=source.display_name,
                            title=article.title,
                            content=article.content,
                            metadata={
                                **article.metadata,
                                "categories": article.categories,
                                "tags": article.tags,
                                "author_names": article.author_names,
                            },
                        )
                    except Exception as exc:
                        return "error", f"mixed classification failed: {exc}", counts
                    is_crypto = classification.target == "crypto"
                    crypto_reason = classification.reason or ""
                    crypto_model_name = self.mixed_classifier.model

                if is_crypto:
                    counts["classified_crypto"] = counts.get("classified_crypto", 0) + 1
                    classified_target = "crypto"
                    article.metadata["classification_model"] = crypto_model_name
                    article.metadata["classification_input_mode"] = crypto_input_mode
                    if crypto_reason:
                        article.metadata["classification_reason"] = crypto_reason
                else:
                    if not match_res.matched:
                        counts["equity_jury_unmatched_discard"] = counts.get("equity_jury_unmatched_discard", 0) + 1
                        counts["classified_discard"] = counts.get("classified_discard", 0) + 1
                        inserted = _mark_seen_item(article.canonical_url, include_fp=True)
                        return ("discard" if inserted else "duplicate"), None, counts
                    jury_verdict = score_equity_jury(
                        title=article.title,
                        content=body_head,
                        threshold=get_jury_threshold(),
                    )
                    if jury_verdict is None:
                        return "error", "equity_jury service unavailable", counts
                    article.metadata["equity_jury"] = {
                        "matched_tickers": list(match_res.matched_tickers),
                        **jury_verdict,
                    }
                    if bool(jury_verdict.get("passed")):
                        counts["equity_jury_passed"] = counts.get("equity_jury_passed", 0) + 1
                        classified_target = "ai"
                        article.metadata["equity_jury_direct_publish"] = True
                        article.metadata["classification_model"] = str(jury_verdict.get("model_version") or "equity-jury-v1")
                        article.metadata["classification_input_mode"] = "headline_first_para"
                        article.metadata["classification_reason"] = (
                            f"equity_jury heat={jury_verdict.get('heat')} "
                            f"votes={jury_verdict.get('votes')}/3 "
                            f"tickers={','.join(match_res.matched_tickers[:5])}"
                        )
                    else:
                        counts["equity_jury_discard"] = counts.get("equity_jury_discard", 0) + 1
                        counts["classified_discard"] = counts.get("classified_discard", 0) + 1
                        inserted = _mark_seen_item(article.canonical_url, include_fp=True)
                        return ("discard" if inserted else "duplicate"), None, counts
            else:
                if jury_mode == "shadow":
                    with self._equity_matcher_lock:
                        if self._equity_matcher is None:
                            self._equity_matcher = EquityAliasMatcher.from_file()
                        equity_matcher = self._equity_matcher
                    match_res = equity_matcher.match(article.title, body_head)
                    if match_res.matched:
                        jury_verdict = score_equity_jury(
                            title=article.title,
                            content=body_head,
                            threshold=get_jury_threshold(),
                        )
                        if jury_verdict is not None:
                            article.metadata["equity_jury"] = {
                                "matched_tickers": list(match_res.matched_tickers),
                                **jury_verdict,
                            }
                if self.mixed_classifier is None:
                    return "error", (self._mixed_classifier_init_error or "mixed source classifier unavailable"), counts
                try:
                    classification = self.mixed_classifier.classify_fulltext(
                        site_display_name=source.display_name,
                        title=article.title,
                        content=article.content,
                        metadata={
                            **article.metadata,
                            "categories": article.categories,
                            "tags": article.tags,
                            "author_names": article.author_names,
                        },
                    )
                except Exception as exc:
                    return "error", f"mixed classification failed: {exc}", counts
                count_key = f"classified_{classification.target}"
                counts[count_key] = counts.get(count_key, 0) + 1
                if classification.target == "discard":
                    inserted = _mark_seen_item(article.canonical_url, include_fp=True)
                    return ("discard" if inserted else "duplicate"), None, counts
                classified_target = classification.target
                article.metadata["classification_model"] = self.mixed_classifier.model
                article.metadata["classification_input_mode"] = "fulltext"
                if classification.reason:
                    article.metadata["classification_reason"] = classification.reason

        if self._is_excluded(
            source,
            title_texts=[article.title],
            body_texts=[article.excerpt, article.content],
            classified_target=classified_target,
        ):
            _mark_seen_item(article.canonical_url, include_fp=True)
            return "excluded", None, counts

        deferred_official_provider: str | None = None
        official_url_mode = _get_official_url_mode()
        if (
            article.metadata.get("capture_route") == "tradingview_sse"
            and urlparse(article.canonical_url).netloc.lower().endswith("tradingview.com")
            and official_url_mode != "off"
        ):
            provider_id = str(article.metadata.get("tv_provider") or "").strip().lower()
            resolved_url = None
            if official_url_mode == "deferred":
                # Official wire feeds lag PR Newswire's go-live by ~30-90s (CDN max-age), so a
                # synchronous lookup right after the SSE event almost always misses and only adds
                # 2-5s to the fast lane. Save now with the TradingView URL; resolve in background.
                if provider_id in {"prnewswire", "business_wire"}:
                    deferred_official_provider = provider_id
            else:
                try:
                    resolved_url = resolve_official_wire_url(provider_id, article.title)
                except Exception:
                    resolved_url = None
            if resolved_url:
                official_url = normalize_url(resolved_url)
                original_tv_url = article.canonical_url
                article = replace(
                    article,
                    source_item_id=official_url,
                    canonical_url=official_url,
                    metadata={
                        **article.metadata,
                        "tv_story_url": original_tv_url,
                        "official_url_resolved": True,
                    },
                )

        if is_wire:
            with self._wire_dedup_lock:
                task_id = self.repository.save_task(source, article, classified_target=classified_target)
        else:
            task_id = self.repository.save_task(source, article, classified_target=classified_target)
        if task_id is None:
            inserted = _mark_seen_item(article.canonical_url, include_fp=True)
            return ("duplicate_new" if inserted else "duplicate"), None, counts
        try:
            self._submit_pipeline_job(
                job_type="write_flow",
                task_id=task_id,
                source=(
                    write_flow_task_source_for_target(classified_target)
                    if classified_target in {"crypto", "ai"}
                    else write_flow_task_source(source)
                ),
                source_item_id=article.canonical_url,
                payload=(
                    {"priority_lane": EQUITY_FAST_LANE}
                    if bool(article.metadata.get("equity_jury_direct_publish"))
                    else None
                ),
            )
        except Exception as exc:
            return "error", f"local pipeline enqueue failed: {exc}", counts
        inserted = _mark_seen_item(article.canonical_url, include_fp=True)
        if inserted and deferred_official_provider:
            self._schedule_official_url_resolution(
                source,
                task_id=task_id,
                tv_url=article.canonical_url,
                title=article.title,
                provider_id=deferred_official_provider,
            )
        return ("saved" if inserted else "duplicate"), None, counts

    def _schedule_official_url_resolution(
        self,
        source: NonMainstreamMediaSource,
        *,
        task_id: int,
        tv_url: str,
        title: str,
        provider_id: str,
    ) -> None:
        if self._stop_event.is_set():
            return
        with self._official_url_lock:
            if self._official_url_executor is None:
                self._official_url_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="wire-official-url")
            executor = self._official_url_executor
        try:
            executor.submit(
                self._resolve_official_url_later,
                source,
                task_id=task_id,
                tv_url=tv_url,
                title=title,
                provider_id=provider_id,
            )
        except RuntimeError:
            return

    def _resolve_official_url_later(
        self,
        source: NonMainstreamMediaSource,
        *,
        task_id: int,
        tv_url: str,
        title: str,
        provider_id: str,
    ) -> str | None:
        started_at = time.monotonic()
        for delay in self.official_url_retry_delays:
            remaining = delay - (time.monotonic() - started_at)
            if remaining > 0 and self._stop_event.wait(remaining):
                return None
            try:
                resolved = resolve_official_wire_url(provider_id, title)
            except Exception:
                resolved = None
            if not resolved:
                continue
            official_url = normalize_url(resolved)
            elapsed = round(time.monotonic() - started_at, 1)
            try:
                updater = getattr(self.repository, "update_task_source_url", None)
                if callable(updater):
                    updater(
                        task_id,
                        official_url,
                        {
                            "tv_story_url": tv_url,
                            "official_url_resolved": True,
                            "official_url_resolved_after_seconds": elapsed,
                        },
                    )
                with self._wire_dedup_lock:
                    self.repository.mark_seen(source, official_url, seeded=False)
            except Exception as exc:
                print(f"[odaily] tv-wire-sse official_url_update_failed task_id={task_id} error={exc}")
                return None
            print(
                f"[odaily] tv-wire-sse official_url_resolved task_id={task_id} "
                f"after_seconds={elapsed} url={official_url}"
            )
            return official_url
        print(f"[odaily] tv-wire-sse official_url_unresolved task_id={task_id} title={title[:70]}")
        return None

    def _save_alert_only_tasks(self, source: NonMainstreamMediaSource, pages: list[Any]) -> SourceRunStats:
        unseen = self.repository.unseen_source_item_ids(source.site_key, [page.source_item_id for page in pages])
        new_count = 0
        saved_count = 0
        item_errors: dict[str, str] = {}
        stale_count = 0
        classified_counts = {
            "classified_crypto": 0,
            "classified_ai": 0,
            "classified_discard": 0,
        }
        for page in pages:
            self._record_processing_heartbeat(source=source, processed_items=new_count + len(item_errors))
            if page.source_item_id not in unseen:
                continue
            if self._is_excluded(source, title_texts=[page.title], body_texts=[page.excerpt]):
                self.repository.mark_seen(source, page.source_item_id, seeded=False)
                continue
            classified_target = None
            classification_metadata: dict[str, Any] | None = None
            if source.source_group == SOURCE_GROUP_MIXED_SOURCE and source.site_key != "bloomberg_news":
                if self.mixed_classifier is None:
                    item_errors[page.source_item_id] = self._mixed_classifier_init_error or "mixed source classifier unavailable"
                    continue
                try:
                    classification = self.mixed_classifier.classify_headline_excerpt(
                        site_display_name=source.display_name,
                        title=page.title,
                        excerpt=page.excerpt,
                        detail_url=page.detail_url,
                        metadata={},
                    )
                except Exception as exc:
                    item_errors[page.source_item_id] = f"mixed classification failed: {exc}"
                    continue
                classified_counts[f"classified_{classification.target}"] += 1
                if classification.target == "discard":
                    if self.repository.mark_seen(source, page.source_item_id, seeded=False):
                        new_count += 1
                    continue
                classified_target = classification.target
                classification_metadata = {
                    "classification_model": self.mixed_classifier.model,
                    "classification_input_mode": "headline_excerpt",
                }
                if classification.reason:
                    classification_metadata["classification_reason"] = classification.reason
            try:
                prepared_page = self._prepare_alert_page(source, page)
            except Exception as exc:
                item_errors[page.source_item_id] = f"detail enrichment failed: {exc}"
                continue
            if prepared_page is None:
                if self.repository.mark_seen(source, page.source_item_id, seeded=False):
                    new_count += 1
                    stale_count += 1
                continue
            if self._is_excluded(
                source,
                title_texts=[prepared_page.title],
                body_texts=[prepared_page.excerpt],
                classified_target=classified_target,
            ):
                self.repository.mark_seen(source, page.source_item_id, seeded=False)
                continue
            task_id = self.repository.save_alert_task(
                source,
                prepared_page,
                classified_target=classified_target,
                classification_metadata=classification_metadata,
            )
            if task_id is None:
                if self.repository.mark_seen(source, page.source_item_id, seeded=False):
                    new_count += 1
                continue
            try:
                self._submit_pipeline_job(
                    job_type="alert_only",
                    task_id=task_id,
                    source=(
                        alert_only_task_source_for_target(classified_target)
                        if classified_target in {"crypto", "ai"}
                        else alert_only_task_source(source)
                    ),
                    source_item_id=page.source_item_id,
                )
            except Exception as exc:
                item_errors[page.source_item_id] = f"local pipeline enqueue failed: {exc}"
                continue
            if self.repository.mark_seen(source, page.source_item_id, seeded=False):
                new_count += 1
                saved_count += 1
        status = "success" if not item_errors else "parse_failed"
        return SourceRunStats(
            source=source,
            status=status,
            candidate_count=len(pages),
            new_count=new_count,
            saved_count=saved_count,
            error=f"{len(item_errors)} alert item(s) failed" if item_errors else None,
            metadata={
                "item_errors": item_errors,
                "stale_count": stale_count,
                **(classified_counts if source.source_group == SOURCE_GROUP_MIXED_SOURCE else {}),
            },
        )

    def _prepare_alert_page(
        self,
        source: NonMainstreamMediaSource,
        page: Any,
    ) -> Any | None:
        if source.site_key == "the_block" and self._is_google_news_discovery_page(page):
            check = evaluate_source_freshness(
                page.published_at,
                window_seconds=self.processing_freshness_window_seconds,
            )
            if not check.is_fresh:
                return None
            return page
        if source.site_key != "ft_crypto":
            return page
        site = self.site_registry.get(source.site_key)
        if site is None:
            raise ValueError(f"site not registered: {source.site_key}")
        article = fetch_article(
            site,
            page,
            timeout_seconds=self.request_timeout_seconds,
            max_attempts=self.max_attempts,
            backoff_seconds=self.backoff_seconds,
        )
        check = evaluate_source_freshness(
            article.published_at,
            window_seconds=self.processing_freshness_window_seconds,
        )
        if not check.is_fresh:
            return None
        published_at_raw = str(article.metadata.get("published_at_raw") or page.published_at_raw or "").strip() or None
        return replace(
            page,
            detail_url=article.canonical_url or page.detail_url,
            title=article.title or page.title,
            excerpt=article.excerpt or page.excerpt,
            published_at=article.published_at,
            published_at_raw=published_at_raw,
        )

    def _is_excluded(
        self,
        source: NonMainstreamMediaSource,
        title_texts: list[str | None],
        *,
        body_texts: list[str | None] | None = None,
        classified_target: str | None = None,
    ) -> bool:
        if self.exclusion_matcher is None:
            return False
        return self.exclusion_matcher.is_excluded(
            scopes=media_source_exclusion_scopes(
                source.source_group,
                classified_target=classified_target,
            ),
            title_texts=title_texts,
            body_texts=body_texts,
        )

    @staticmethod
    def _is_google_news_discovery_page(page: Any) -> bool:
        discovery_url = str(getattr(page, "discovery_url", "") or "").strip()
        if not discovery_url:
            return False
        return urlparse(discovery_url).netloc.lower() in {"news.google.com", "www.news.google.com"}

    def _submit_pipeline_job(
        self,
        *,
        job_type: str,
        task_id: int,
        source: str,
        source_item_id: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        if self.pipeline_client is None:
            return
        kwargs: dict[str, Any] = {
            "job_type": job_type,  # type: ignore[arg-type]
            "task_id": task_id,
            "source": source,
            "source_item_id": source_item_id,
        }
        if payload:
            kwargs["payload"] = payload
        self.pipeline_client.submit_job(**kwargs)

    def _record_heartbeat(
        self,
        *,
        stats: list[SourceRunStats],
        source_count: int,
        success: bool | None = None,
        error: str | None = None,
    ) -> None:
        if not hasattr(self.repository, "record_worker_heartbeat"):
            return
        failed = [item for item in stats if item.status != "success"]
        succeeded = [item for item in stats if item.status == "success"]
        ok = success if success is not None else not stats or bool(succeeded)
        status = "ok" if not failed else ("degraded" if ok else "failed")
        heartbeat_error = error or ("; ".join(item.error or item.status for item in failed) if failed else None)
        metadata: dict[str, Any] = {
            "sources": source_count,
            "processed_sources": len(stats),
            "failed_sources": len(failed),
            "saved_count": sum(item.saved_count for item in stats),
            "new_count": sum(item.new_count for item in stats),
            "seeded_count": sum(item.seeded_count for item in stats),
            "classified_crypto": sum(int(item.metadata.get("classified_crypto", 0)) for item in stats),
            "classified_ai": sum(int(item.metadata.get("classified_ai", 0)) for item in stats),
            "classified_discard": sum(int(item.metadata.get("classified_discard", 0)) for item in stats),
            "sites": [
                {
                    "site_key": item.source.site_key,
                    "status": item.status,
                    "candidate_count": item.candidate_count,
                    "seeded_count": item.seeded_count,
                    "new_count": item.new_count,
                    "saved_count": item.saved_count,
                    "elapsed_seconds": item.metadata.get("elapsed_seconds"),
                    "error": item.error,
                    "failure_details": heartbeat_failure_details(item),
                    "classified_crypto": int(item.metadata.get("classified_crypto", 0)),
                    "classified_ai": int(item.metadata.get("classified_ai", 0)),
                    "classified_discard": int(item.metadata.get("classified_discard", 0)),
                }
                for item in stats
            ],
        }
        try:
            with self._heartbeat_lock:
                self._heartbeat.send(status=status, success=ok, error=heartbeat_error, metadata=metadata)
        except Exception as exc:
            print(f"[odaily] non-mainstream media heartbeat failed: {exc}")

    def _record_processing_heartbeat(self, *, source: NonMainstreamMediaSource, processed_items: int) -> None:
        """Keep long-running source polls visible to the supervisor."""
        try:
            with self._heartbeat_lock:
                self._heartbeat.send(
                    status="ok",
                    success=True,
                    metadata={"phase": "processing", "current_site": source.site_key, "processed_items": processed_items},
                )
        except Exception as exc:
            print(f"[odaily] non-mainstream media processing heartbeat failed: {exc}")


def heartbeat_failure_details(stats: SourceRunStats, *, limit: int = 5) -> dict[str, str]:
    raw = (
        stats.metadata.get("detail_errors")
        or stats.metadata.get("item_errors")
        or {}
    )
    if not isinstance(raw, dict):
        return {}
    return {
        str(key)[:500]: str(value)[:500]
        for key, value in list(raw.items())[:limit]
    }


def source_interval_seconds(source: NonMainstreamMediaSource, settings: NonMainstreamMediaSettings) -> int:
    return source.interval_seconds or settings.global_interval_seconds
