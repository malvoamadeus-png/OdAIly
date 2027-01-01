from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter

from .models import TweetCandidate


DEFAULT_X_WEB_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36"
)
STREAM_SCRIPT_PATTERN = re.compile(
    r"<script[^>]*data-graphql-request-stream[^>]*>(.*?)</script>",
    re.IGNORECASE | re.DOTALL,
)
STOP_REDIRECT_TOKENS = (
    "/login",
    "/i/flow/login",
    "/account/access",
    "/account/suspended",
    "/i/flow/consent",
    "/challenge",
    "/verify",
    "/locked",
)
STOP_BODY_MARKERS = (
    "your account is suspended",
    "your account has been locked",
    "verify you are human",
    "are you a robot",
)


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _clean_handle(value: Any) -> str:
    return str(value or "").strip().lstrip("@")


def _format_twitter_created_at(created_at_ms: Any, fallback_raw: Any = None) -> str | None:
    if isinstance(created_at_ms, (int, float)) and created_at_ms > 0:
        dt = datetime.fromtimestamp(float(created_at_ms) / 1000.0, tz=UTC)
        return dt.strftime("%a %b %d %H:%M:%S +0000 %Y")
    if isinstance(created_at_ms, str) and created_at_ms.strip().isdigit():
        dt = datetime.fromtimestamp(int(created_at_ms.strip()) / 1000.0, tz=UTC)
        return dt.strftime("%a %b %d %H:%M:%S +0000 %Y")
    raw = str(fallback_raw or "").strip()
    return raw or None


def load_x_list_auth_env(path: Path | str) -> dict[str, str]:
    """Read X List SSR credentials from a restricted env file without leaking values."""
    env_path = Path(path)
    if not env_path.exists():
        return {}
    out: dict[str, str] = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        out[key.strip()] = value.strip().strip('"').strip("'")
    return out


DEFAULT_X_LIST_AUTH_PREFIXES: tuple[str, ...] = ("HOTTOPIC_X_LIST", "X_CAPTURE_LIST", "X_LIST")
DEFAULT_X_LIST_AUTH_KEY_GROUPS: tuple[tuple[str, str, str], ...] = (
    ("HOTTOPIC_X_LIST_ID", "HOTTOPIC_X_LIST_AUTH_TOKEN", "HOTTOPIC_X_LIST_CT0"),
    ("X_CAPTURE_LIST_ID", "X_CAPTURE_LIST_AUTH_TOKEN", "X_CAPTURE_LIST_CT0"),
    ("X_LIST_ID", "X_AUTH_TOKEN", "X_CT0"),
)


@dataclass(frozen=True, slots=True)
class XListAuthSlot:
    slot: str
    list_id: str
    auth_token: str
    ct0: str


def _pick_env_key(env_map: Mapping[str, str], keys: Sequence[str], suffix: str = "") -> str:
    for base_key in keys:
        val = str(env_map.get(f"{base_key}{suffix}") or "").strip()
        if val:
            return val
    return ""


def _resolve_key_groups(prefixes: Sequence[str]) -> tuple[tuple[str, str, str], ...]:
    if tuple(prefixes) == DEFAULT_X_LIST_AUTH_PREFIXES:
        return DEFAULT_X_LIST_AUTH_KEY_GROUPS
    groups: list[tuple[str, str, str]] = []
    for prefix in prefixes:
        if prefix == "X_LIST":
            groups.append(("X_LIST_ID", "X_AUTH_TOKEN", "X_CT0"))
        else:
            groups.append((f"{prefix}_ID", f"{prefix}_AUTH_TOKEN", f"{prefix}_CT0"))
    return tuple(groups)


def parse_x_list_auth_slots(
    env_map: Mapping[str, str],
    *,
    prefixes: Sequence[str] = DEFAULT_X_LIST_AUTH_PREFIXES,
) -> list[XListAuthSlot]:
    """Parse numbered X List credential slots (e.g. X_LIST_ID_1..N), falling back to unnumbered keys."""
    key_groups = _resolve_key_groups(prefixes)
    id_keys = [group[0] for group in key_groups]
    auth_keys = [group[1] for group in key_groups]
    ct0_keys = [group[2] for group in key_groups]

    slot_indices: set[int] = set()
    escaped = "|".join(re.escape(k) for k in id_keys)
    pattern = re.compile(rf"^(?:{escaped})_(\d+)$")
    for key in env_map:
        match = pattern.match(str(key).strip())
        if match:
            slot_indices.add(int(match.group(1)))

    slots: list[XListAuthSlot] = []
    if slot_indices:
        for idx in sorted(slot_indices):
            suffix = f"_{idx}"
            list_id = _pick_env_key(env_map, id_keys, suffix)
            auth_token = _pick_env_key(env_map, auth_keys, suffix)
            ct0 = _pick_env_key(env_map, ct0_keys, suffix)
            if list_id and auth_token and ct0:
                slots.append(
                    XListAuthSlot(
                        slot=str(idx),
                        list_id=list_id,
                        auth_token=auth_token,
                        ct0=ct0,
                    )
                )
        return slots

    list_id = _pick_env_key(env_map, id_keys)
    auth_token = _pick_env_key(env_map, auth_keys)
    ct0 = _pick_env_key(env_map, ct0_keys)
    if list_id and auth_token and ct0:
        slots.append(XListAuthSlot(slot="1", list_id=list_id, auth_token=auth_token, ct0=ct0))
    return slots


def load_x_list_member_handles_with_list_id(path: Path | str | None) -> tuple[str | None, set[str] | None]:
    """Load (list_id, lowercased member handles) from sync_state.json or a plain JSON list/dict.

    Returns (None, None) when no file is configured, the file does not exist, or JSON parsing fails.
    """
    if path is None:
        return None, None
    file_path = Path(path)
    if not file_path.exists():
        return None, None
    try:
        payload = json.loads(file_path.read_text(encoding="utf-8"))
    except Exception:
        return None, None

    handles: set[str] = set()
    if isinstance(payload, list):
        for item in payload:
            handle = _clean_handle(item.get("username") if isinstance(item, dict) else item).lower()
            if handle:
                handles.add(handle)
        return None, handles

    if isinstance(payload, dict):
        list_id = str(payload.get("list_id") or "").strip() or None
        for key in ("members", "existing_members", "added", "skipped_existing"):
            values = payload.get(key)
            if isinstance(values, list):
                for item in values:
                    handle = _clean_handle(item.get("username") if isinstance(item, dict) else item).lower()
                    if handle:
                        handles.add(handle)
        return list_id, handles

    return None, None


def load_x_list_member_handles(path: Path | str | None) -> set[str] | None:
    """Load lowercased member handles from sync_state.json or a plain JSON list/dict.

    Returns None when no file is configured or the file does not exist (caller decides coverage policy).
    """
    _list_id, handles = load_x_list_member_handles_with_list_id(path)
    return handles


def _unwrap_tweet_node(node: Any) -> dict[str, Any] | None:
    if not isinstance(node, dict):
        return None
    typename = node.get("__typename")
    if typename == "TweetWithVisibilityResults":
        inner = node.get("tweet")
        return inner if isinstance(inner, dict) else None
    if typename == "Tweet" or (node.get("rest_id") and (node.get("details") or node.get("legacy"))):
        return node
    return None


def _extract_user_info(tweet: dict[str, Any]) -> tuple[str, str, str]:
    core = tweet.get("core") if isinstance(tweet.get("core"), dict) else {}
    user_results = core.get("user_results") if isinstance(core.get("user_results"), dict) else {}
    user = user_results.get("result") if isinstance(user_results.get("result"), dict) else {}
    u_core = user.get("core") if isinstance(user.get("core"), dict) else {}
    u_legacy = user.get("legacy") if isinstance(user.get("legacy"), dict) else {}
    screen_name = _clean_handle(u_core.get("screen_name") or u_legacy.get("screen_name"))
    display_name = str(u_core.get("name") or u_legacy.get("name") or screen_name).strip()
    user_id = str(user.get("rest_id") or "").strip()
    return screen_name, display_name, user_id


def _extract_tweet_text(tweet: dict[str, Any]) -> str:
    note_tweet = tweet.get("note_tweet") if isinstance(tweet.get("note_tweet"), dict) else {}
    note_results = note_tweet.get("note_tweet_results") if isinstance(note_tweet.get("note_tweet_results"), dict) else {}
    note_result = note_results.get("result") if isinstance(note_results.get("result"), dict) else {}
    note_text = str(note_result.get("text") or "").strip()
    if note_text:
        return note_text
    details = tweet.get("details") if isinstance(tweet.get("details"), dict) else {}
    legacy = tweet.get("legacy") if isinstance(tweet.get("legacy"), dict) else {}
    return str(details.get("full_text") or legacy.get("full_text") or "").strip()


def _extract_media_urls(tweet: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    sources: list[Any] = []
    if isinstance(tweet.get("media_entities2"), list):
        sources.extend(tweet["media_entities2"])
    legacy = tweet.get("legacy") if isinstance(tweet.get("legacy"), dict) else {}
    for parent_key in ("extended_entities", "entities"):
        parent = legacy.get(parent_key)
        if isinstance(parent, dict) and isinstance(parent.get("media"), list):
            sources.extend(parent["media"])
    for item in sources:
        if not isinstance(item, dict):
            continue
        url = str(item.get("media_url_https") or item.get("url") or "").strip()
        if url and url not in urls:
            urls.append(url)
    return urls


def _is_pure_retweet(tweet: dict[str, Any], text: str) -> bool:
    legacy = tweet.get("legacy") if isinstance(tweet.get("legacy"), dict) else {}
    if any(
        bool(container.get(key))
        for container in (tweet, legacy)
        for key in ("retweeted_status_results", "retweeted_status_result", "retweeted_tweet_results")
    ):
        return True
    return text.startswith("RT @")


def _extract_reply_info(tweet: dict[str, Any]) -> tuple[str | None, str | None, dict[str, Any] | None]:
    details = tweet.get("details") if isinstance(tweet.get("details"), dict) else {}
    legacy = tweet.get("legacy") if isinstance(tweet.get("legacy"), dict) else {}

    reply_to_results = tweet.get("reply_to_results") if isinstance(tweet.get("reply_to_results"), dict) else {}
    reply_to_id = str(
        reply_to_results.get("rest_id")
        or details.get("in_reply_to_status_id_str")
        or legacy.get("in_reply_to_status_id_str")
        or ""
    ).strip() or None

    reply_to_user_results = (
        tweet.get("reply_to_user_results") if isinstance(tweet.get("reply_to_user_results"), dict) else {}
    )
    reply_user_res = (
        reply_to_user_results.get("result") if isinstance(reply_to_user_results.get("result"), dict) else {}
    )
    reply_user_core = reply_user_res.get("core") if isinstance(reply_user_res.get("core"), dict) else {}
    reply_user_legacy = reply_user_res.get("legacy") if isinstance(reply_user_res.get("legacy"), dict) else {}
    reply_screen_name = _clean_handle(
        reply_user_core.get("screen_name")
        or reply_user_legacy.get("screen_name")
        or details.get("in_reply_to_screen_name")
        or legacy.get("in_reply_to_screen_name")
    ) or None

    embedded_parent = _unwrap_tweet_node(reply_to_results.get("result"))
    if embedded_parent is not None and not reply_to_id:
        reply_to_id = str(embedded_parent.get("rest_id") or "").strip() or None
    if embedded_parent is not None and not reply_screen_name:
        parent_sn, _, _ = _extract_user_info(embedded_parent)
        reply_screen_name = parent_sn or None

    return reply_to_id, reply_screen_name, embedded_parent


def _article_richness(article: dict[str, Any]) -> tuple[int, int, int]:
    content_state = article.get("content_state")
    has_blocks = int(isinstance(content_state, dict) and bool(content_state.get("blocks")))
    plain_len = len(str(article.get("plain_text") or "").strip())
    title_len = len(str(article.get("title") or "").strip())
    return (has_blocks, plain_len, title_len)


def _index_ssr_entities(payload: Any) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Collect page-wide Tweet and ArticleEntity maps from SSR stream payloads."""
    tweets_by_id: dict[str, dict[str, Any]] = {}
    articles_by_id: dict[str, dict[str, Any]] = {}

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            tn = node.get("__typename")
            if tn == "ArticleEntity":
                for key in (str(node.get("id") or "").strip(), str(node.get("rest_id") or "").strip()):
                    if not key:
                        continue
                    prev = articles_by_id.get(key)
                    if prev is None or _article_richness(node) > _article_richness(prev):
                        articles_by_id[key] = node
            tweet = _unwrap_tweet_node(node)
            if tweet is not None:
                rid = str(tweet.get("rest_id") or "").strip()
                if rid:
                    prev_t = tweets_by_id.get(rid)
                    if prev_t is None or len(tweet) > len(prev_t):
                        tweets_by_id[rid] = tweet
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(payload)
    return tweets_by_id, articles_by_id


def _normalize_article(
    article_field: Any,
    *,
    articles_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    if not isinstance(article_field, dict):
        return None
    art_res = article_field.get("article_results")
    entity = art_res.get("result") if isinstance(art_res, dict) and isinstance(art_res.get("result"), dict) else article_field
    if not isinstance(entity, dict):
        return None

    best = entity
    for key in (str(entity.get("id") or "").strip(), str(entity.get("rest_id") or "").strip()):
        if key and key in articles_by_id:
            candidate = articles_by_id[key]
            if _article_richness(candidate) > _article_richness(best):
                best = candidate

    article_id = str(best.get("rest_id") or best.get("id") or entity.get("rest_id") or entity.get("id") or "").strip()
    title = str(best.get("title") or entity.get("title") or "").strip()
    preview_text = str(best.get("preview_text") or entity.get("preview_text") or "").strip()
    plain_text = str(best.get("plain_text") or "").strip()
    content_state = best.get("content_state")

    out: dict[str, Any] = {}
    if article_id:
        out["id"] = article_id
    if title:
        out["title"] = title
    if isinstance(content_state, dict) and isinstance(content_state.get("blocks"), list):
        out["content"] = content_state
    if plain_text:
        out["body"] = plain_text
    elif preview_text:
        out["preview_text"] = preview_text
    return out or None


def normalize_ssr_tweet_to_fxtwitter(
    tweet: dict[str, Any],
    *,
    tweets_by_id: dict[str, dict[str, Any]] | None = None,
    articles_by_id: dict[str, dict[str, Any]] | None = None,
    depth: int = 0,
) -> dict[str, Any]:
    """Convert an X SSR Relay Tweet dict into the FXTwitter detail/timeline payload shape."""
    tweets_map = tweets_by_id or {}
    articles_map = articles_by_id or {}

    rest_id = str(tweet.get("rest_id") or "").strip()
    screen_name, display_name, user_id = _extract_user_info(tweet)
    details = tweet.get("details") if isinstance(tweet.get("details"), dict) else {}
    legacy = tweet.get("legacy") if isinstance(tweet.get("legacy"), dict) else {}
    counts = tweet.get("counts") if isinstance(tweet.get("counts"), dict) else {}
    views = tweet.get("views") if isinstance(tweet.get("views"), dict) else {}

    text = _extract_tweet_text(tweet)
    created_at = _format_twitter_created_at(
        details.get("created_at_ms") or legacy.get("created_at_ms"),
        fallback_raw=legacy.get("created_at"),
    )
    media_urls = _extract_media_urls(tweet)

    normalized: dict[str, Any] = {
        "id": rest_id,
        "url": f"https://x.com/{screen_name}/status/{rest_id}" if (screen_name and rest_id) else "",
        "text": text,
        "created_at": created_at or "",
        "author": {
            "id": user_id,
            "screen_name": screen_name,
            "name": display_name,
        },
        "replies": _int(counts.get("reply_count") or legacy.get("reply_count")),
        "reposts": _int(counts.get("retweet_count") or legacy.get("retweet_count")),
        "retweets": _int(counts.get("retweet_count") or legacy.get("retweet_count")),
        "quotes": _int(counts.get("quote_count") or legacy.get("quote_count")),
        "likes": _int(counts.get("favorite_count") or legacy.get("favorite_count")),
        "bookmarks": _int(counts.get("bookmark_count") or legacy.get("bookmark_count")),
        "views": _int(views.get("count")),
    }
    if media_urls:
        normalized["media"] = {"all": [{"url": u} for u in media_urls]}

    article = _normalize_article(tweet.get("article"), articles_by_id=articles_map)
    if article is not None:
        normalized["article"] = article

    if depth < 3:
        quoted_container = tweet.get("quoted_tweet_results") or tweet.get("quoted_status_result")
        quoted_raw = _unwrap_tweet_node(quoted_container.get("result") if isinstance(quoted_container, dict) else None)
        if quoted_raw is not None:
            q_id = str(quoted_raw.get("rest_id") or "").strip()
            if q_id and q_id in tweets_map and len(tweets_map[q_id]) > len(quoted_raw):
                quoted_raw = tweets_map[q_id]
            normalized["quote"] = normalize_ssr_tweet_to_fxtwitter(
                quoted_raw,
                tweets_by_id=tweets_map,
                articles_by_id=articles_map,
                depth=depth + 1,
            )

        reply_to_id, reply_screen_name, embedded_parent = _extract_reply_info(tweet)
        if reply_to_id:
            normalized["replying_to"] = {
                "status": reply_to_id,
                "screen_name": reply_screen_name or "",
            }
            parent_node = tweets_map.get(reply_to_id) or embedded_parent
            if parent_node is not None:
                normalized["replying_to_status"] = normalize_ssr_tweet_to_fxtwitter(
                    parent_node,
                    tweets_by_id=tweets_map,
                    articles_by_id=articles_map,
                    depth=depth + 1,
                )

    return normalized


@dataclass(frozen=True, slots=True)
class XListSSRParseResult:
    has_stream: bool
    entries_count: int
    candidates: list[TweetCandidate]
    candidates_by_author: dict[str, list[TweetCandidate]]
    skipped_retweets: int = 0
    skipped_cross_replies: int = 0
    list_name: str | None = None


def parse_x_list_ssr_html(html: str) -> XListSSRParseResult:
    """Extract normalized TweetCandidates from X's SSR List HTML response."""
    scripts = list(STREAM_SCRIPT_PATTERN.finditer(html))
    if not scripts:
        return XListSSRParseResult(
            has_stream=False,
            entries_count=0,
            candidates=[],
            candidates_by_author={},
        )

    parsed_chunks: list[Any] = []
    entries: list[dict[str, Any]] = []
    list_name: str | None = None

    def walk_entries(node: Any) -> None:
        nonlocal list_name
        if isinstance(node, dict):
            if node.get("__typename") == "TimelineAddEntries" and isinstance(node.get("entries"), list):
                entries.extend(node["entries"])
            if "list_by_rest_id_v2" in node and isinstance(node["list_by_rest_id_v2"], dict) and list_name is None:
                raw_name = node["list_by_rest_id_v2"].get("name")
                if isinstance(raw_name, str) and raw_name.strip():
                    list_name = raw_name.strip()
            for v in node.values():
                walk_entries(v)
        elif isinstance(node, list):
            for v in node:
                walk_entries(v)

    for match in scripts:
        try:
            chunk = json.loads(match.group(1))
        except Exception:
            continue
        parsed_chunks.append(chunk)
        walk_entries(chunk)

    tweets_by_id, articles_by_id = _index_ssr_entities(parsed_chunks)

    seen_ids: set[str] = set()
    candidates: list[TweetCandidate] = []
    by_author: dict[str, list[TweetCandidate]] = {}
    skipped_retweets = 0
    skipped_cross_replies = 0

    def process_tweet_node(node: Any) -> None:
        nonlocal skipped_retweets, skipped_cross_replies
        tweet = _unwrap_tweet_node(node)
        if tweet is None:
            return
        rest_id = str(tweet.get("rest_id") or "").strip()
        if not rest_id or rest_id in seen_ids:
            return
        screen_name, display_name, _user_id = _extract_user_info(tweet)
        if not screen_name:
            return
        seen_ids.add(rest_id)

        text = _extract_tweet_text(tweet)
        if _is_pure_retweet(tweet, text):
            skipped_retweets += 1
            return

        _reply_id, reply_screen_name, _parent = _extract_reply_info(tweet)
        if reply_screen_name and reply_screen_name.casefold() != screen_name.casefold():
            skipped_cross_replies += 1
            return

        normalized = normalize_ssr_tweet_to_fxtwitter(
            tweet,
            tweets_by_id=tweets_by_id,
            articles_by_id=articles_by_id,
        )
        media_urls = [
            str(item.get("url") or "").strip()
            for item in ((normalized.get("media") or {}).get("all") or [])
            if isinstance(item, dict) and str(item.get("url") or "").strip()
        ]
        candidate = TweetCandidate(
            tweet_id=rest_id,
            author_username=screen_name,
            author_display_name=display_name or screen_name,
            text=str(normalized.get("text") or ""),
            created_at_raw=str(normalized.get("created_at") or "").strip() or None,
            reply_count=_int(normalized.get("replies")),
            retweet_count=_int(normalized.get("reposts")),
            like_count=_int(normalized.get("likes")),
            bookmark_count=_int(normalized.get("bookmarks")),
            view_count=_int(normalized.get("views")),
            media_urls=media_urls,
            source="x_list_ssr",
            raw_payload=normalized,
        )
        candidates.append(candidate)
        by_author.setdefault(screen_name.lower(), []).append(candidate)

    for entry in entries:
        content = entry.get("content") if isinstance(entry.get("content"), dict) else {}
        ic = content.get("itemContent") if isinstance(content.get("itemContent"), dict) else {}
        tr = (ic.get("tweet_results") or {}).get("result") if isinstance(ic.get("tweet_results"), dict) else None
        process_tweet_node(tr)
        for mod_item in content.get("items") or []:
            mic = ((mod_item.get("item") or {}).get("itemContent") or {}) if isinstance(mod_item, dict) else {}
            tr2 = (mic.get("tweet_results") or {}).get("result") if isinstance(mic.get("tweet_results"), dict) else None
            process_tweet_node(tr2)

    return XListSSRParseResult(
        has_stream=True,
        entries_count=len(entries),
        candidates=candidates,
        candidates_by_author=by_author,
        skipped_retweets=skipped_retweets,
        skipped_cross_replies=skipped_cross_replies,
        list_name=list_name,
    )


def parse_x_status_ssr_html(html: str, *, tweet_id: str) -> dict[str, Any]:
    """Extract an FXTwitter-compatible detail dict from X's SSR status page HTML."""
    scripts = list(STREAM_SCRIPT_PATTERN.finditer(html))
    if not scripts:
        return {}
    parsed_chunks: list[Any] = []
    for match in scripts:
        try:
            parsed_chunks.append(json.loads(match.group(1)))
        except Exception:
            continue
    tweets_by_id, articles_by_id = _index_ssr_entities(parsed_chunks)
    target = tweets_by_id.get(str(tweet_id).strip())
    if target is None:
        return {}
    return normalize_ssr_tweet_to_fxtwitter(
        target,
        tweets_by_id=tweets_by_id,
        articles_by_id=articles_by_id,
    )


class XListCircuitBreaker:
    """Protect the burner X account and route traffic back to FXTwitter on failures."""

    def __init__(
        self,
        *,
        transient_failure_threshold: int = 3,
        transient_cooldown_seconds: float = 300.0,
        auth_cooldown_seconds: float = 1800.0,
        rate_limit_first_wait_seconds: float = 60.0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.transient_failure_threshold = max(1, int(transient_failure_threshold))
        self.transient_cooldown_seconds = max(5.0, float(transient_cooldown_seconds))
        self.auth_cooldown_seconds = max(30.0, float(auth_cooldown_seconds))
        self.rate_limit_first_wait_seconds = max(5.0, float(rate_limit_first_wait_seconds))
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._open_until = 0.0
        self._open_reason: str | None = None
        self._probe_in_flight = False
        self._consec_transient = 0
        self._consec_429 = 0
        self._recent_429: list[float] = []

    def is_open(self) -> bool:
        with self._lock:
            return self._monotonic() < self._open_until

    def open_reason(self) -> str | None:
        with self._lock:
            return self._open_reason if self._open_until > 0.0 else None

    def seconds_until_probe(self) -> float:
        with self._lock:
            if self._open_until <= 0.0:
                return 0.0
            return max(0.0, self._open_until - self._monotonic())

    def acquire_mode(self) -> Literal["primary", "probe", "open"]:
        with self._lock:
            now = self._monotonic()
            if now < self._open_until:
                return "open"
            if self._open_until > 0.0:
                if self._probe_in_flight:
                    return "open"
                self._probe_in_flight = True
                return "probe"
            return "primary"

    def record_success(self, *, was_probe: bool = False) -> bool:
        with self._lock:
            recovered = self._open_until > 0.0 or was_probe
            self._open_until = 0.0
            self._open_reason = None
            self._probe_in_flight = False
            self._consec_transient = 0
            self._consec_429 = 0
            return recovered

    def reset(self) -> None:
        with self._lock:
            self._open_until = 0.0
            self._open_reason = None
            self._probe_in_flight = False
            self._consec_transient = 0
            self._consec_429 = 0
            self._recent_429.clear()

    def record_auth_failure(self, reason: str, *, was_probe: bool = False) -> tuple[bool, float]:
        with self._lock:
            newly_opened = self._open_until <= 0.0 and not was_probe
            self._probe_in_flight = False
            self._open_reason = reason
            self._open_until = self._monotonic() + self.auth_cooldown_seconds
            return newly_opened, self.auth_cooldown_seconds

    def record_rate_limit(self, *, was_probe: bool = False) -> tuple[bool, float]:
        with self._lock:
            now = self._monotonic()
            self._probe_in_flight = False
            self._consec_429 += 1
            self._recent_429 = [t for t in self._recent_429 if now - t < 3600.0]
            self._recent_429.append(now)
            if was_probe or self._consec_429 >= 2 or len(self._recent_429) >= 3:
                newly_opened = self._open_until <= 0.0 and not was_probe
                self._open_reason = f"http_429(consec={self._consec_429},1h={len(self._recent_429)})"
                self._open_until = now + self.transient_cooldown_seconds
                return newly_opened, self.transient_cooldown_seconds
            return False, self.rate_limit_first_wait_seconds

    def record_transient_failure(self, reason: str, *, was_probe: bool = False) -> tuple[bool, float]:
        with self._lock:
            now = self._monotonic()
            self._probe_in_flight = False
            self._consec_transient += 1
            if was_probe or self._consec_transient >= self.transient_failure_threshold:
                newly_opened = self._open_until <= 0.0 and not was_probe
                self._open_reason = reason
                self._open_until = now + self.transient_cooldown_seconds
                return newly_opened, self.transient_cooldown_seconds
            return False, 0.0

    def release_probe_if_aborted(self, *, was_probe: bool) -> None:
        if not was_probe:
            return
        with self._lock:
            self._probe_in_flight = False


@dataclass(frozen=True, slots=True)
class XListPollResult:
    ok: bool
    attempt_url: str
    candidates_by_author: dict[str, list[TweetCandidate]] = field(default_factory=dict)
    entries_count: int = 0
    total_candidates: int = 0
    status_code: int | None = None
    error: str | None = None
    circuit_opened: bool = False
    circuit_recovered: bool = False
    wait_seconds: float = 0.0


class XListSSRClient:
    """Read-only X List & Status SSR client using a logged-in burner account cookie."""

    def __init__(
        self,
        *,
        list_id: str,
        auth_token: str,
        ct0: str,
        auth_env_file: Path | str | None = None,
        timeout_seconds: float = 15.0,
        connect_timeout_seconds: float = 5.0,
        user_agent: str = DEFAULT_X_WEB_USER_AGENT,
        circuit: XListCircuitBreaker | None = None,
        slot_suffix: str = "",
    ) -> None:
        self.list_id = str(list_id).strip()
        self._auth_token = str(auth_token).strip()
        self._ct0 = str(ct0).strip()
        self.auth_env_file = Path(auth_env_file) if auth_env_file else None
        self.slot_suffix = str(slot_suffix or "").strip()
        self._auth_env_mtime: float | None = self._current_env_mtime()
        self.timeout_seconds = max(2.0, float(timeout_seconds))
        self.connect_timeout_seconds = max(1.0, float(connect_timeout_seconds))
        self.user_agent = user_agent
        self.circuit = circuit or XListCircuitBreaker()
        self._cred_lock = threading.Lock()
        self._session_local = threading.local()
        self._sessions: list[requests.Session] = []
        self._sessions_lock = threading.Lock()

    @property
    def list_url(self) -> str:
        with self._cred_lock:
            return f"https://x.com/i/lists/{self.list_id}"

    def _current_env_mtime(self) -> float | None:
        if self.auth_env_file is None:
            return None
        try:
            return self.auth_env_file.stat().st_mtime
        except OSError:
            return None

    def reload_credentials_if_changed(self) -> bool:
        """Reload credentials if auth_env_file was updated on disk; resets open auth circuit."""
        if self.auth_env_file is None:
            return False
        mtime = self._current_env_mtime()
        if mtime is None or mtime == self._auth_env_mtime:
            return False
        data = load_x_list_auth_env(self.auth_env_file)
        if self.slot_suffix:
            id_keys = [group[0] for group in DEFAULT_X_LIST_AUTH_KEY_GROUPS]
            auth_keys = [group[1] for group in DEFAULT_X_LIST_AUTH_KEY_GROUPS]
            ct0_keys = [group[2] for group in DEFAULT_X_LIST_AUTH_KEY_GROUPS]
            new_list_id = _pick_env_key(data, id_keys, self.slot_suffix)
            new_auth = _pick_env_key(data, auth_keys, self.slot_suffix)
            new_ct0 = _pick_env_key(data, ct0_keys, self.slot_suffix)
        else:
            new_list_id = str(data.get("X_CAPTURE_LIST_ID") or data.get("X_LIST_ID") or "").strip()
            new_auth = str(data.get("X_CAPTURE_LIST_AUTH_TOKEN") or data.get("X_AUTH_TOKEN") or "").strip()
            new_ct0 = str(data.get("X_CAPTURE_LIST_CT0") or data.get("X_CT0") or "").strip()
        if not (new_list_id and new_auth and new_ct0):
            return False
        with self._cred_lock:
            changed = (
                new_list_id != self.list_id
                or new_auth != self._auth_token
                or new_ct0 != self._ct0
            )
            self.list_id = new_list_id
            self._auth_token = new_auth
            self._ct0 = new_ct0
            self._auth_env_mtime = mtime
        if changed:
            self.circuit.reset()
        return changed

    def _get_session(self) -> requests.Session:
        session = getattr(self._session_local, "session", None)
        if session is None:
            session = requests.Session()
            adapter = HTTPAdapter(pool_connections=4, pool_maxsize=16)
            session.mount("https://", adapter)
            session.mount("http://", adapter)
            self._session_local.session = session
            with self._sessions_lock:
                self._sessions.append(session)
        return session

    def close(self) -> None:
        with self._sessions_lock:
            sessions = list(self._sessions)
            self._sessions.clear()
        for session in sessions:
            try:
                session.close()
            except Exception:
                pass

    def _build_headers(self) -> dict[str, str]:
        with self._cred_lock:
            cookie = f"auth_token={self._auth_token}; ct0={self._ct0}"
        return {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate",
            "Cookie": cookie,
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
        }

    def _maybe_update_ct0_from_response(self, response: requests.Response) -> None:
        new_ct0 = response.cookies.get("ct0")
        if new_ct0 and new_ct0.strip():
            with self._cred_lock:
                if new_ct0.strip() != self._ct0:
                    self._ct0 = new_ct0.strip()

    def _classify_auth_block(self, response: requests.Response) -> str | None:
        if response.status_code in (401, 403):
            return f"http_{response.status_code}"
        final_path = urlparse(response.url).path.lower()
        if any(token in final_path for token in STOP_REDIRECT_TOKENS):
            return f"redirect:{final_path}"
        if response.status_code == 200:
            head_lower = response.text[:20000].lower()
            for marker in STOP_BODY_MARKERS:
                if marker in head_lower:
                    return f"body_marker:{marker}"
        return None

    def fetch_list_timeline(self) -> XListPollResult:
        self.reload_credentials_if_changed()
        url = self.list_url
        mode = self.circuit.acquire_mode()
        if mode == "open":
            return XListPollResult(
                ok=False,
                attempt_url=url,
                error=f"list circuit open ({self.circuit.open_reason() or 'cooldown'})",
            )
        was_probe = mode == "probe"
        resolved = False
        try:
            response = self._get_session().get(
                url,
                headers=self._build_headers(),
                timeout=(min(self.connect_timeout_seconds, self.timeout_seconds), self.timeout_seconds),
                allow_redirects=True,
            )
            self._maybe_update_ct0_from_response(response)
            auth_reason = self._classify_auth_block(response)
            if auth_reason is not None:
                resolved = True
                opened, wait_s = self.circuit.record_auth_failure(auth_reason, was_probe=was_probe)
                return XListPollResult(
                    ok=False,
                    attempt_url=url,
                    status_code=response.status_code,
                    error=f"X List auth/access blocked ({auth_reason})",
                    circuit_opened=opened,
                    wait_seconds=wait_s,
                )
            if response.status_code == 429:
                resolved = True
                opened, wait_s = self.circuit.record_rate_limit(was_probe=was_probe)
                return XListPollResult(
                    ok=False,
                    attempt_url=url,
                    status_code=429,
                    error="X List HTTP 429 rate limited",
                    circuit_opened=opened,
                    wait_seconds=wait_s,
                )
            if response.status_code != 200:
                resolved = True
                reason = f"http_{response.status_code}"
                opened, wait_s = self.circuit.record_transient_failure(reason, was_probe=was_probe)
                return XListPollResult(
                    ok=False,
                    attempt_url=url,
                    status_code=response.status_code,
                    error=f"X List HTTP {response.status_code}",
                    circuit_opened=opened,
                    wait_seconds=wait_s,
                )

            parsed = parse_x_list_ssr_html(response.text)
            if not parsed.has_stream or parsed.entries_count == 0:
                resolved = True
                reason = "empty_or_no_stream"
                opened, wait_s = self.circuit.record_transient_failure(reason, was_probe=was_probe)
                return XListPollResult(
                    ok=False,
                    attempt_url=url,
                    status_code=200,
                    error="X List SSR returned no timeline stream entries",
                    circuit_opened=opened,
                    wait_seconds=wait_s,
                )

            resolved = True
            recovered = self.circuit.record_success(was_probe=was_probe)
            return XListPollResult(
                ok=True,
                attempt_url=url,
                candidates_by_author=parsed.candidates_by_author,
                entries_count=parsed.entries_count,
                total_candidates=len(parsed.candidates),
                status_code=200,
                circuit_recovered=recovered,
            )
        except Exception as exc:
            resolved = True
            reason = f"network:{type(exc).__name__}"
            opened, wait_s = self.circuit.record_transient_failure(reason, was_probe=was_probe)
            return XListPollResult(
                ok=False,
                attempt_url=url,
                error=f"X List request failed: {type(exc).__name__}: {str(exc)[:180]}",
                circuit_opened=opened,
                wait_seconds=wait_s,
            )
        finally:
            if was_probe and not resolved:
                self.circuit.release_probe_if_aborted(was_probe=True)

    def fetch_detail(self, username: str, tweet_id: str) -> dict[str, Any]:
        """Fallback detail fetch via X SSR status page, returning FXTwitter-compatible dict."""
        self.reload_credentials_if_changed()
        if self.circuit.is_open():
            raise RuntimeError(f"X SSR circuit open ({self.circuit.open_reason() or 'cooldown'})")
        normalized_user = _clean_handle(username)
        normalized_id = str(tweet_id).strip()
        if not normalized_user or not normalized_id:
            return {}
        url = f"https://x.com/{normalized_user}/status/{normalized_id}"
        response = self._get_session().get(
            url,
            headers=self._build_headers(),
            timeout=(min(self.connect_timeout_seconds, self.timeout_seconds), self.timeout_seconds),
            allow_redirects=True,
        )
        self._maybe_update_ct0_from_response(response)
        auth_reason = self._classify_auth_block(response)
        if auth_reason is not None:
            self.circuit.record_auth_failure(f"detail:{auth_reason}")
            raise RuntimeError(f"X status SSR blocked ({auth_reason})")
        if response.status_code == 429:
            self.circuit.record_rate_limit()
            raise RuntimeError("X status SSR HTTP 429 rate limited")
        response.raise_for_status()
        detail = parse_x_status_ssr_html(response.text, tweet_id=normalized_id)
        if not detail:
            raise ValueError(f"X status SSR missing tweet {normalized_id}")
        return detail
