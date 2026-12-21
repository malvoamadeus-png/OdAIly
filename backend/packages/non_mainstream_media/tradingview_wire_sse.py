from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable
from urllib.parse import quote

import requests

from .fetcher import (
    clean_body_text,
    clean_inline_text,
    is_globenewswire_release_url,
    normalize_url,
    parse_unix_timestamp,
)
from .models import ParsedArticle


TV_NEWS_FLOW_URL = "https://news-mediator.tradingview.com/news-flow/v2/news"
TV_SSE_CHANNEL_BASE_URL = "https://notifications.tradingview.com/news/channel"
TV_STORY_URL = "https://news-headlines.tradingview.com/v2/story"
TV_WIRE_PROVIDERS = ("business_wire", "globenewswire", "prnewswire")
TV_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Origin": "https://www.tradingview.com",
    "Accept": "application/json, */*",
}

_BLOCK_TYPES = frozenset({"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "blockquote", "div"})
_CONTAINER_TYPES = frozenset({"root", "ul", "ol", "table", "tbody", "thead", "tfoot"})
_CELL_TYPES = frozenset({"td", "th"})
_BACKOFF_SCHEDULE_SECONDS = (2.0, 5.0, 15.0, 30.0)
_MAX_SEEN_STORY_IDS = 2000


def _render_ast_node(node: Any) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(_render_ast_node(child) for child in node)
    if not isinstance(node, dict):
        return ""

    node_type = str(node.get("type") or "").lower()
    params = node.get("params") if isinstance(node.get("params"), dict) else {}
    children = node.get("children")

    if node_type == "br":
        return "\n"
    if node_type == "symbol":
        return str(params.get("text") or params.get("symbol") or "")
    if node_type in {"url", "a"}:
        inner = _render_ast_node(children).strip() if children else ""
        return inner or str(params.get("linkText") or params.get("text") or "")
    if node_type in _CONTAINER_TYPES:
        parts: list[str] = []
        if isinstance(children, list):
            for child in children:
                rendered = _render_ast_node(child).strip()
                if rendered:
                    parts.append(rendered)
        return "\n".join(parts)
    if node_type in _BLOCK_TYPES:
        if node_type == "tr" and isinstance(children, list):
            cells = [_render_ast_node(child).strip() for child in children]
            return " ".join(cell for cell in cells if cell)
        rendered = _render_ast_node(children).strip()
        return f"{rendered}\n" if rendered else ""
    if node_type in _CELL_TYPES:
        if isinstance(children, list):
            parts = [_render_ast_node(child).strip() for child in children]
            return " ".join(part for part in parts if part)
        return _render_ast_node(children).strip()
    return _render_ast_node(children)


def render_tradingview_ast_description(node: Any) -> str:
    if node is None:
        return ""
    return clean_body_text(_render_ast_node(node))


def _extract_provider_id(payload: dict[str, Any]) -> str:
    provider = payload.get("provider")
    if isinstance(provider, dict):
        return str(provider.get("id") or "").strip().lower()
    return str(provider or "").strip().lower()


def parse_tradingview_wire_story(
    payload: dict[str, Any],
    *,
    prn_target_site_key: str = "prnewswire_global",
) -> tuple[str, ParsedArticle] | None:
    if not isinstance(payload, dict):
        return None
    provider_id = _extract_provider_id(payload)
    if provider_id == "business_wire":
        target_site_key = "business_wire"
    elif provider_id == "globenewswire":
        target_site_key = "globenewswire"
    elif provider_id == "prnewswire":
        target_site_key = prn_target_site_key
    else:
        return None

    story_id = str(payload.get("id") or "").strip()
    title = clean_inline_text(str(payload.get("title") or ""))
    published_at = parse_unix_timestamp(payload.get("published"))
    if not title or published_at is None:
        return None

    content = render_tradingview_ast_description(payload.get("astDescription"))
    short_description = clean_body_text(str(payload.get("shortDescription") or ""))
    if not content and len(short_description) >= 120:
        content = short_description
    if not content:
        return None

    raw_link = str(payload.get("link") or "").strip()
    story_path = str(payload.get("storyPath") or "").strip()
    if provider_id == "globenewswire" and raw_link and is_globenewswire_release_url(raw_link):
        canonical_url = normalize_url(raw_link)
    elif story_path.startswith("/"):
        canonical_url = normalize_url(f"https://www.tradingview.com{story_path}")
    elif raw_link:
        canonical_url = normalize_url(raw_link)
    else:
        return None

    related_symbols = [
        str(sym.get("symbol"))
        for sym in (payload.get("relatedSymbols") or [])
        if isinstance(sym, dict) and sym.get("symbol")
    ]
    excerpt = clean_inline_text(str(payload.get("shortDescription") or "")) or content[:240]

    article = ParsedArticle(
        source_item_id=canonical_url,
        canonical_url=canonical_url,
        title=title,
        content=content,
        published_at=published_at,
        excerpt=excerpt,
        content_format="tradingview_wire_article",
        raw_payload={
            "tv_story_id": story_id,
            "provider": provider_id,
            "link": payload.get("link"),
            "story_path": payload.get("storyPath"),
        },
        metadata={
            "capture_route": "tradingview_sse",
            "tv_story_id": story_id,
            "tv_provider": provider_id,
            "related_symbols": related_symbols,
        },
    )
    return target_site_key, article


class TradingViewWireSSEListener:
    def __init__(
        self,
        *,
        on_article: Callable[[str, ParsedArticle], None],
        stop_event: threading.Event,
        prn_target_site_key_getter: Callable[[], str] = lambda: "prnewswire_global",
        channel_refresh_seconds: float = 1800.0,
        max_story_workers: int = 6,
        idle_read_timeout_seconds: float = 300.0,
    ) -> None:
        self._on_article = on_article
        self._stop_event = stop_event
        self._prn_target_site_key_getter = prn_target_site_key_getter
        self._channel_refresh_seconds = max(60.0, float(channel_refresh_seconds))
        self._max_story_workers = max(1, int(max_story_workers))
        self._idle_read_timeout_seconds = max(10.0, float(idle_read_timeout_seconds))
        self._seen_lock = threading.Lock()
        self._seen_story_ids: OrderedDict[str, None] = OrderedDict()
        self._initialized = False
        self._active_lock = threading.Lock()
        self._active_response: requests.Response | None = None
        self._executor: ThreadPoolExecutor | None = None

    def close(self) -> None:
        with self._active_lock:
            resp = self._active_response
            self._active_response = None
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass

    def _mark_story_seen(self, story_id: str) -> bool:
        with self._seen_lock:
            if story_id in self._seen_story_ids:
                return False
            self._seen_story_ids[story_id] = None
            while len(self._seen_story_ids) > _MAX_SEEN_STORY_IDS:
                self._seen_story_ids.popitem(last=False)
            return True

    def _fetch_channel_snapshot(self, session: requests.Session) -> tuple[str, list[dict[str, Any]]]:
        url = (
            f"{TV_NEWS_FLOW_URL}"
            f"?filter=lang:en"
            f"&filter=provider:{','.join(TV_WIRE_PROVIDERS)}"
            f"&client=screener"
            f"&streaming=true"
            f"&_={int(time.time() * 1000)}"
        )
        response = session.get(url, headers=TV_HEADERS, timeout=(10.0, 10.0))
        response.raise_for_status()
        payload = response.json()
        streaming = payload.get("streaming") if isinstance(payload, dict) else None
        channel = str((streaming or {}).get("channel") or "").strip()
        if not channel:
            raise RuntimeError("TradingView news-flow response missing streaming channel")
        items = payload.get("items") if isinstance(payload.get("items"), list) else []
        return channel, [item for item in items if isinstance(item, dict)]

    def _fetch_and_emit(self, story_id: str) -> None:
        if self._stop_event.is_set():
            return
        started_at = time.monotonic()
        try:
            url = f"{TV_STORY_URL}?id={quote(story_id, safe=':,.-_')}&lang=en"
            response = requests.get(url, headers=TV_HEADERS, timeout=(5.0, 8.0))
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            print(f"[odaily] tv-wire-sse story_fetch_failed story_id={story_id} error={exc}")
            return
        elapsed = round(time.monotonic() - started_at, 3)
        parsed = parse_tradingview_wire_story(
            payload,
            prn_target_site_key=self._prn_target_site_key_getter(),
        )
        if parsed is None:
            return
        site_key, article = parsed
        updated_article = ParsedArticle(
            source_item_id=article.source_item_id,
            canonical_url=article.canonical_url,
            title=article.title,
            content=article.content,
            published_at=article.published_at,
            author_names=article.author_names,
            tags=article.tags,
            categories=article.categories,
            excerpt=article.excerpt,
            content_format=article.content_format,
            raw_payload=article.raw_payload,
            metadata={**article.metadata, "capture_elapsed_seconds": elapsed},
        )
        try:
            self._on_article(site_key, updated_article)
        except Exception as exc:
            print(f"[odaily] tv-wire-sse emit_failed site={site_key} story_id={story_id} error={exc}")

    def _dispatch_story(self, story_id: str) -> None:
        if not story_id or not self._mark_story_seen(story_id):
            return
        executor = self._executor
        if executor is not None and not self._stop_event.is_set():
            executor.submit(self._fetch_and_emit, story_id)

    def _stream_channel(self, session: requests.Session, channel: str) -> None:
        url = f"{TV_SSE_CHANNEL_BASE_URL}/{channel}"
        deadline = time.monotonic() + self._channel_refresh_seconds
        stream_headers = {**TV_HEADERS, "Accept": "text/event-stream"}
        with session.get(
            url,
            headers=stream_headers,
            stream=True,
            timeout=(10.0, self._idle_read_timeout_seconds),
        ) as response:
            response.raise_for_status()
            with self._active_lock:
                self._active_response = response
            try:
                for line in response.iter_lines(chunk_size=1, decode_unicode=True):
                    if self._stop_event.is_set() or time.monotonic() >= deadline:
                        return
                    if not line or not line.startswith("data:"):
                        continue
                    try:
                        evt = json.loads(line[5:].strip())
                    except (ValueError, TypeError):
                        continue
                    news = evt.get("news") if isinstance(evt, dict) else None
                    story_id = str((news or {}).get("story_id") or "").strip()
                    if story_id:
                        self._dispatch_story(story_id)
            finally:
                with self._active_lock:
                    if self._active_response is response:
                        self._active_response = None

    def run_forever(self) -> None:
        attempt = 0
        with (
            requests.Session() as stream_session,
            ThreadPoolExecutor(max_workers=self._max_story_workers, thread_name_prefix="tv-wire-story") as executor,
        ):
            self._executor = executor
            try:
                print(
                    "[odaily] tv-wire-sse listener started. "
                    f"providers={','.join(TV_WIRE_PROVIDERS)}"
                )
                while not self._stop_event.is_set():
                    try:
                        channel, items = self._fetch_channel_snapshot(stream_session)
                        if not self._initialized:
                            for item in items:
                                sid = str(item.get("id") or "").strip()
                                if sid:
                                    self._mark_story_seen(sid)
                            self._initialized = True
                            print(f"[odaily] tv-wire-sse seeded={len(items)} channel={channel}")
                        else:
                            for item in items:
                                sid = str(item.get("id") or "").strip()
                                if sid:
                                    self._dispatch_story(sid)
                        attempt = 0
                        self._stream_channel(stream_session, channel)
                    except requests.exceptions.ReadTimeout:
                        if self._stop_event.is_set():
                            break
                        attempt = 0
                        continue
                    except Exception as exc:
                        if self._stop_event.is_set():
                            break
                        delay = _BACKOFF_SCHEDULE_SECONDS[min(attempt, len(_BACKOFF_SCHEDULE_SECONDS) - 1)]
                        attempt += 1
                        print(f"[odaily] tv-wire-sse reconnect in {delay:.0f}s error={type(exc).__name__}: {exc}")
                        self._stop_event.wait(delay)
            finally:
                self.close()
                self._executor = None
