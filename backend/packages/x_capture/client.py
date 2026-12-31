from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import requests
from requests.adapters import HTTPAdapter

from packages.common.fxtwitter_fallback import (
    FXTWITTER_BASE_URL,
    RETRYABLE_FXTWITTER_HTTP_STATUSES,
    FxTwitterPrimaryCircuit,
    XAnonymousUserLookup,
    XUserIdCache,
    extract_http_status,
    filter_with_replies_results,
    recover_fxtwitter_timeline,
)
from .models import CaptureRecord, TimelineAttempt, TweetCandidate
from .token_identity import (
    TokenSymbolResolver,
    normalize_token_symbol,
    replace_token_ca_tokens,
    resolve_token_symbol_with_gmgn,
)


USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,15}$")
RESERVED_PATHS = {
    "home",
    "explore",
    "i",
    "search",
    "messages",
    "notifications",
    "settings",
    "tos",
    "privacy",
    "compose",
}


def normalize_username(value: str) -> str:
    raw = value.strip()
    if not raw:
        raise ValueError("username is empty")
    if raw.startswith("@"):
        raw = raw[1:]
    if "://" not in raw and "/" not in raw:
        username = raw
    else:
        if "://" not in raw:
            raw = "https://" + raw.lstrip("/")
        parsed = urllib.parse.urlparse(raw)
        host = parsed.netloc.lower()
        if host not in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}:
            raise ValueError("profile URL must point to x.com or twitter.com")
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) != 1:
            raise ValueError("profile URL must be a direct user profile URL")
        username = parts[0].lstrip("@")
    if username.lower() in RESERVED_PATHS or not USERNAME_PATTERN.fullmatch(username):
        raise ValueError(f"invalid Twitter/X username: {username!r}")
    return username


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return str(value.get("text") or "").strip()
    return ""


def _media_urls(payload: dict[str, Any]) -> list[str]:
    media = payload.get("media")
    items: list[Any] = []
    if isinstance(media, dict) and isinstance(media.get("all"), list):
        items = media["all"]
    elif isinstance(media, list):
        items = media

    urls: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or item.get("thumbnail_url") or "").strip()
        if url and url not in urls:
            urls.append(url)
    return urls


def _article_content_blocks(article: dict[str, Any]) -> list[dict[str, Any]]:
    content = article.get("content")
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except (TypeError, ValueError):
            content = None
    if not isinstance(content, dict):
        return []
    blocks = content.get("blocks")
    return [block for block in blocks if isinstance(block, dict)] if isinstance(blocks, list) else []


def _article_text(article: dict[str, Any]) -> str:
    lines: list[str] = []
    for block in _article_content_blocks(article):
        text = _text(block.get("text"))
        if not text:
            continue
        block_type = str(block.get("type") or "unstyled")
        if block_type == "header-one":
            text = f"# {text}"
        elif block_type == "header-two":
            text = f"## {text}"
        elif block_type == "header-three":
            text = f"### {text}"
        elif block_type == "blockquote":
            text = f"> {text}"
        elif block_type == "unordered-list-item":
            text = f"- {text}"
        elif block_type == "ordered-list-item":
            text = f"1. {text}"
        lines.append(text)

    if lines:
        return "\n".join(lines)
    return _text(article.get("body") or article.get("text") or article.get("preview_text"))


def _find_articles(payload: dict[str, Any]) -> list[dict[str, Any]]:
    articles: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            article = value.get("article")
            if isinstance(article, dict):
                identity = (
                    str(article.get("id") or ""),
                    _text(article.get("title")),
                    _article_text(article),
                )
                if identity not in seen and (identity[0] or identity[1] or identity[2]):
                    seen.add(identity)
                    articles.append(article)
            for nested in value.values():
                visit(nested)
        elif isinstance(value, list):
            for nested in value:
                visit(nested)

    # Historical posts' Articles belong to their own context layers.
    visit({key: value for key, value in payload.items() if key not in {*QUOTE_KEYS, "replying_to_status"}})
    return articles


QUOTE_KEYS = ("quote", "quoted_tweet", "quote_tweet", "quoted_status")
QUOTE_ID_KEYS = ("quote_id", "quoted_tweet_id", "quoted_status_id")
LINK_ONLY_URL_PATTERN = re.compile(r"(?:https?://|www\.)[^\s<>()]+", re.IGNORECASE)
LINK_ONLY_TRAILING_PUNCTUATION = " \t\r\n.,;:!?，。；：！？、()[]{}<>【】（）［］｛｝\"'“”‘’"
_LINK_LABEL_STRIP_CHARS = f"{LINK_ONLY_TRAILING_PUNCTUATION}↓⬇👇🔗\ufe0f"
_LINK_LABEL_FOOTER_PATTERN = re.compile(r"^powered\s+by\s+@[A-Za-z0-9_]+$", re.IGNORECASE)
_LINK_LABEL_MODIFIER = (
    r"(?:\d+|old|new|buying|selling|main|multisig|deposit|withdrawal|hot|cold|whale|"
    r"team|dev|hacker|exploiter|tornado|early|miner|dashboard|chart|token|contract|sec)"
)
_LINK_LABEL_NOUN = (
    r"(?:address(?:es)?|wallet(?:s)?|entity|entities|contract(?:s)?|ca|"
    r"tx|txid|transaction(?:s)?|receiver|explorer|dashboard|filing|source(?:s)?|link(?:s)?)"
)
_LINK_LABEL_PREFIX_PATTERN = re.compile(
    rf"^(?:(?:{_LINK_LABEL_MODIFIER}\s+){{0,3}}{_LINK_LABEL_NOUN}|"
    r"track(?:\s+(?:this\s+)?(?:whale|address|wallet|entity|it))?(?:\s+(?:at|here))?)$",
    re.IGNORECASE,
)


def has_context_reference(payload: dict[str, Any]) -> bool:
    replying_to = payload.get("replying_to")
    return bool(
        any(payload.get(key) for key in (*QUOTE_KEYS, *QUOTE_ID_KEYS, "replying_to_status"))
        or (isinstance(replying_to, dict) and replying_to.get("status"))
    )


def _context_ref(payload: dict[str, Any]) -> tuple[dict[str, Any], str, str] | None:
    for key in QUOTE_KEYS:
        value = payload.get(key)
        if isinstance(value, dict) and value:
            quote_id = str(value.get("id") or value.get("id_str") or "").strip()
            if quote_id:
                return value, quote_id, "quote"
        elif isinstance(value, (str, int)) and str(value).strip():
            return {"id": str(value)}, str(value), "quote"
    for key in QUOTE_ID_KEYS:
        value = str(payload.get(key) or "").strip()
        if value:
            return {"id": value}, value, "quote"
    reply = payload.get("replying_to")
    status = payload.get("replying_to_status")
    embedded = status if isinstance(status, dict) else {}
    reply_id = str(embedded.get("id") or embedded.get("status") or (status if not isinstance(status, dict) else "") or "").strip()
    if not reply_id and isinstance(reply, dict):
        reply_id = str(reply.get("status") or "").strip()
    if reply_id:
        embedded = {**embedded, "id": reply_id}
        if isinstance(reply, dict):
            embedded.setdefault("url", reply.get("url"))
            embedded.setdefault("author", {"screen_name": reply.get("screen_name")})
        elif isinstance(reply, str):
            embedded.setdefault("author", {"screen_name": reply})
        return embedded, reply_id, "reply"
    return None


def _context_item(payload: dict[str, Any], tweet_id: str, relation: str) -> dict[str, Any]:
    author = payload.get("author") if isinstance(payload.get("author"), dict) else {}
    username = str(author.get("screen_name") or payload.get("author_username") or "").strip().lstrip("@")
    text, _ = _compose_x_content(_text(payload.get("text") or payload.get("raw_text")), _find_articles(payload))
    return {
        "id": tweet_id,
        "relation": relation,
        "url": str(payload.get("url") or (f"https://x.com/{username}/status/{tweet_id}" if username else "")),
        "author_username": username,
        "author_display_name": str(author.get("name") or "").strip(),
        "created_at": str(payload.get("created_at") or "").strip(),
        "text": text,
    }


def _compose_x_content(post_text: str, articles: list[dict[str, Any]]) -> tuple[str, list[str]]:
    if not articles:
        return post_text, []

    sections: list[str] = []
    if post_text:
        sections.append(f"【普通帖子】\n{post_text}")

    article_titles: list[str] = []
    for article in articles:
        title = _text(article.get("title"))
        body = _article_text(article)
        if title:
            article_titles.append(title)
        if not title and not body:
            continue
        article_lines = ["【X文章】"]
        if title:
            article_lines.append(f"标题：{title}")
        if body:
            article_lines.append(f"正文：{body}")
        sections.append("\n".join(article_lines))

    return "\n".join(sections), article_titles


def parse_twitter_created_at(value: str | None) -> str | None:
    if not value:
        return None
    raw = value.strip()
    try:
        return datetime.strptime(raw, "%a %b %d %H:%M:%S %z %Y").isoformat()
    except ValueError:
        return None


def candidate_from_fxtwitter(payload: dict[str, Any]) -> TweetCandidate | None:
    tweet_id = str(payload.get("id") or "").strip()
    author = payload.get("author") if isinstance(payload.get("author"), dict) else {}
    username = str(author.get("screen_name") or "").strip().lstrip("@")
    if not tweet_id or not username:
        return None
    return TweetCandidate(
        tweet_id=tweet_id,
        author_username=username,
        author_display_name=str(author.get("name") or username).strip(),
        text=_text(payload.get("text") or payload.get("raw_text")),
        created_at_raw=str(payload.get("created_at") or "").strip() or None,
        reply_count=_int(payload.get("replies")),
        retweet_count=_int(payload.get("reposts") or payload.get("retweets")),
        like_count=_int(payload.get("likes")),
        bookmark_count=_int(payload.get("bookmarks")),
        view_count=_int(payload.get("views")),
        media_urls=_media_urls(payload),
        raw_payload=payload,
    )


def is_link_only_candidate(candidate: TweetCandidate) -> bool:
    """Return True when a post only carries external links and short link-label prefixes without news facts."""
    if candidate.media_urls or _find_articles(candidate.raw_payload):
        return False

    if not LINK_ONLY_URL_PATTERN.search(candidate.text):
        return False

    for raw_line in candidate.text.splitlines():
        line = raw_line.strip(_LINK_LABEL_STRIP_CHARS)
        if not line or _LINK_LABEL_FOOTER_PATTERN.fullmatch(line):
            continue
        remaining = LINK_ONLY_URL_PATTERN.sub("", line).strip(_LINK_LABEL_STRIP_CHARS)
        if not remaining:
            continue
        if not _LINK_LABEL_PREFIX_PATTERN.fullmatch(remaining):
            return False

    return True


_ORIGINAL_REQUESTS_GET = requests.get


def _should_retry_timeline_error(exc: Exception) -> bool:
    if isinstance(exc, requests.HTTPError):
        status = exc.response.status_code if exc.response is not None else None
        return status in {404, 408, 425} or (status is not None and status >= 500)
    return isinstance(
        exc,
        (
            requests.Timeout,
            requests.ConnectionError,
            requests.exceptions.ChunkedEncodingError,
            TimeoutError,
            ConnectionError,
        ),
    )


class FXTwitterClient:
    def __init__(
        self,
        *,
        timeout_seconds: float = 20.0,
        connect_timeout_seconds: float = 3.0,
        timeline_timeout_seconds: float = 7.0,
        timeline_retries: int = 1,
        timeline_retry_delay_seconds: float = 0.35,
        user_agent: str = "odaily-x-capture/1.0",
        token_symbol_resolver: TokenSymbolResolver = resolve_token_symbol_with_gmgn,
        before_request: Callable[[], None] | None = None,
        user_id_cache: XUserIdCache | None = None,
        user_id_cache_path: Path | str | None = None,
        user_lookup: XAnonymousUserLookup | None = None,
        timeline_mode: Literal["auto", "primary", "id_with_replies"] = "auto",
        primary_circuit_failure_threshold: int = 3,
        primary_circuit_cooldown_seconds: float = 300.0,
        primary_circuit: FxTwitterPrimaryCircuit | None = None,
        detail_fallback: Callable[[str, str], dict[str, Any]] | None = None,
    ) -> None:
        normalized_mode = str(timeline_mode or "auto").strip().lower()
        if normalized_mode not in {"auto", "primary", "id_with_replies"}:
            raise ValueError(f"Unsupported FXTwitter timeline_mode: {timeline_mode!r}")
        self.timeout_seconds = float(timeout_seconds)
        self.connect_timeout_seconds = max(0.5, float(connect_timeout_seconds))
        self.timeline_timeout_seconds = max(1.0, float(timeline_timeout_seconds))
        self.timeline_retries = max(0, int(timeline_retries))
        self.timeline_retry_delay_seconds = max(0.0, float(timeline_retry_delay_seconds))
        self.user_agent = user_agent
        self.token_symbol_resolver = token_symbol_resolver
        self.before_request = before_request
        self.timeline_mode: Literal["auto", "primary", "id_with_replies"] = normalized_mode  # type: ignore[assignment]
        self.user_id_cache = user_id_cache or XUserIdCache(
            cache_path=Path(user_id_cache_path) if user_id_cache_path is not None else None
        )
        self._owns_user_lookup = user_lookup is None
        self.user_lookup = user_lookup or XAnonymousUserLookup(
            timeout_seconds=min(self.timeline_timeout_seconds, 5.0),
        )
        self._primary_circuit = primary_circuit or FxTwitterPrimaryCircuit(
            failure_threshold=primary_circuit_failure_threshold,
            cooldown_seconds=primary_circuit_cooldown_seconds,
        )
        self.detail_fallback = detail_fallback
        self._token_symbol_cache: dict[tuple[tuple[str, ...], str], str | None] = {}
        self._token_symbol_cache_lock = threading.Lock()
        self._profile_cache: dict[str, dict[str, Any]] = {}
        self._profile_cache_lock = threading.Lock()
        self._session_local = threading.local()
        self._sessions: list[requests.Session] = []
        self._sessions_lock = threading.Lock()

    def _get_session(self) -> requests.Session:
        session = getattr(self._session_local, "session", None)
        if session is None:
            session = requests.Session()
            adapter = HTTPAdapter(pool_connections=16, pool_maxsize=64)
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
        self.user_id_cache.flush()
        if self._owns_user_lookup:
            self.user_lookup.close()

    def _resolve_token_symbol(self, chains: tuple[str, ...], address: str) -> str | None:
        cache_key = (chains, address.casefold())
        with self._token_symbol_cache_lock:
            if cache_key in self._token_symbol_cache:
                return self._token_symbol_cache[cache_key]
            try:
                symbol = normalize_token_symbol(self.token_symbol_resolver(chains, address))
            except Exception as exc:
                print(
                    "[odaily] x-capture GMGN token identity lookup failed "
                    f"address={address} error={type(exc).__name__}: {str(exc)[:200]}"
                )
                symbol = None
            self._token_symbol_cache[cache_key] = symbol
            return symbol

    def _request_timeout(self, read_timeout_seconds: float) -> tuple[float, float]:
        read_timeout = max(0.5, float(read_timeout_seconds))
        return (min(self.connect_timeout_seconds, read_timeout), read_timeout)

    def _get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        timeout_seconds: float | None = None,
        before_request: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        hook = before_request if before_request is not None else self.before_request
        if hook is not None:
            hook()
        request_timeout = self._request_timeout(
            self.timeout_seconds if timeout_seconds is None else timeout_seconds
        )
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json,text/plain,*/*",
            "Accept-Encoding": "gzip, deflate",
        }
        if requests.get is not _ORIGINAL_REQUESTS_GET:
            response = requests.get(url, params=params, headers=headers, timeout=request_timeout)
        else:
            response = self._get_session().get(url, params=params, headers=headers, timeout=request_timeout)
        if response.status_code == 204:
            return {}
        response.raise_for_status()
        payload = response.json()
        return payload if isinstance(payload, dict) else {}

    def _fetch_timeline_via_id_with_replies(
        self,
        normalized: str,
        *,
        count: int,
        max_retries: int,
        before_request: Callable[[], None] | None,
    ) -> tuple[list[dict[str, Any]] | None, str, str | None, bool]:
        primary_url = f"{FXTWITTER_BASE_URL}/2/profile/{normalized}/statuses"
        user_id = self.user_id_cache.get(normalized)
        from_cache = user_id is not None
        if user_id is None:
            lookup = self.user_lookup.lookup(normalized)
            if lookup.status == "found" and lookup.user_id:
                user_id = lookup.user_id
                self.user_id_cache.remember(normalized, user_id)
            elif lookup.status == "not_found":
                self.user_id_cache.forget(normalized)
                return None, primary_url, f"X account not found ({lookup.reason or 'user_missing'})", True
            else:
                return None, primary_url, None, False

        reverified = not from_cache
        attempt = 0
        while True:
            bypass_url = f"{FXTWITTER_BASE_URL}/2/profile/id:{user_id}/statuses"
            try:
                payload = self._get_json(
                    bypass_url,
                    params={"count": max(1, min(count, 100)), "with_replies": 1},
                    timeout_seconds=self.timeline_timeout_seconds,
                    before_request=before_request,
                )
                payload_code = payload.get("code")
                raw_results = payload.get("results")
                if isinstance(raw_results, list) and not (
                    isinstance(payload_code, int)
                    and payload_code in RETRYABLE_FXTWITTER_HTTP_STATUSES
                    and not raw_results
                ):
                    self.user_id_cache.learn_from_fxtwitter_results(normalized, raw_results)
                    filtered = filter_with_replies_results(
                        raw_results,
                        screen_name=normalized,
                        include_reposts=False,
                    )
                    return filtered, bypass_url, None, True
                exc: Exception = RuntimeError(
                    f"FXTwitter bypass returned invalid timeline response (code={payload_code!r})"
                )
                status: int | None = payload_code if isinstance(payload_code, int) else None
            except Exception as err:
                exc = err
                status = extract_http_status(err)

            if status == 429:
                return None, bypass_url, str(exc), True

            if status == 404 and not reverified:
                reverified = True
                lookup = self.user_lookup.lookup(normalized)
                if lookup.status == "found" and lookup.user_id and lookup.user_id != user_id:
                    user_id = lookup.user_id
                    self.user_id_cache.remember(normalized, user_id)
                    continue
                if lookup.status == "not_found":
                    self.user_id_cache.forget(normalized)
                    return None, bypass_url, f"X account not found ({lookup.reason or 'user_missing'})", True

            should_retry = status in RETRYABLE_FXTWITTER_HTTP_STATUSES or _should_retry_timeline_error(exc)
            if attempt >= max_retries or not should_retry:
                return None, bypass_url, str(exc), True
            if self.timeline_retry_delay_seconds > 0:
                time.sleep(self.timeline_retry_delay_seconds * (attempt + 1))
            attempt += 1

    def fetch_timeline(
        self,
        username: str,
        *,
        count: int = 20,
        retries: int | None = None,
        before_request: Callable[[], None] | None = None,
    ) -> tuple[list[TweetCandidate], TimelineAttempt]:
        normalized = normalize_username(username)
        url = f"{FXTWITTER_BASE_URL}/2/profile/{normalized}/statuses"
        max_retries = self.timeline_retries if retries is None else max(0, int(retries))
        results: Any = None
        attempt_url = url
        bypass_handled = False
        use_circuit = self.timeline_mode == "auto"
        route: Literal["primary", "probe", "bypass"] = "primary"

        if self.timeline_mode == "id_with_replies":
            route = "bypass"
        elif use_circuit:
            route = self._primary_circuit.acquire_mode()

        if route == "bypass":
            filtered, attempt_url, bypass_error, terminal = self._fetch_timeline_via_id_with_replies(
                normalized,
                count=count,
                max_retries=max_retries,
                before_request=before_request,
            )
            if terminal:
                if filtered is None:
                    return [], TimelineAttempt("fxtwitter", "fetch_failed", attempt_url, bypass_error or "fetch failed")
                results = filtered
                bypass_handled = True

        if not bypass_handled:
            was_probe = use_circuit and route == "probe"
            effective_retries = 0 if was_probe else max_retries
            probe_resolved = False
            payload: dict[str, Any] | None = None
            last_error: Exception | None = None
            primary_status: int | None = None
            try:
                for attempt in range(effective_retries + 1):
                    try:
                        payload = self._get_json(
                            url,
                            params={"count": max(1, min(count, 100))},
                            timeout_seconds=self.timeline_timeout_seconds,
                            before_request=before_request,
                        )
                        break
                    except Exception as exc:
                        last_error = exc
                        primary_status = extract_http_status(exc)
                        if attempt >= effective_retries or not _should_retry_timeline_error(exc):
                            break
                        if self.timeline_retry_delay_seconds > 0:
                            time.sleep(self.timeline_retry_delay_seconds * (attempt + 1))

                if payload is not None:
                    payload_code = payload.get("code")
                    results = payload.get("results")
                    if isinstance(payload_code, int) and payload_code in RETRYABLE_FXTWITTER_HTTP_STATUSES and not results:
                        last_error = RuntimeError(f"FXTwitter returned code {payload_code}")
                        primary_status = payload_code
                        payload = None

                if payload is not None:
                    if use_circuit:
                        probe_resolved = True
                        was_open = self._primary_circuit.record_primary_success(was_probe=was_probe)
                        if was_open:
                            print("[odaily] fxtwitter primary circuit closed; resuming primary timeline endpoint")
                else:
                    if last_error is not None and primary_status in RETRYABLE_FXTWITTER_HTTP_STATUSES:
                        fallback = recover_fxtwitter_timeline(
                            screen_name=normalized,
                            count=count,
                            primary_url=url,
                            primary_error=last_error,
                            primary_status=primary_status,
                            fetch_url=lambda fb_url, fb_params: self._get_json(
                                fb_url,
                                params=fb_params,
                                timeout_seconds=self.timeline_timeout_seconds,
                            ),
                            user_id_cache=self.user_id_cache,
                            resolve_user=self.user_lookup.lookup,
                            include_reposts=False,
                            before_fallback_request=before_request,
                        )
                        if use_circuit:
                            probe_resolved = True
                            opened = self._primary_circuit.record_primary_failure(
                                was_probe=was_probe,
                                fallback_succeeded=fallback.ok,
                            )
                            if opened and not was_probe:
                                print(
                                    "[odaily] fxtwitter primary circuit opened "
                                    f"cooldown={int(self._primary_circuit.cooldown_seconds)}s; "
                                    "routing directly to id+with_replies"
                                )
                        if not fallback.ok:
                            return [], TimelineAttempt(
                                "fxtwitter",
                                "fetch_failed",
                                fallback.url,
                                fallback.error_message or str(last_error),
                            )
                        results = fallback.results
                        attempt_url = fallback.url
                    else:
                        return [], TimelineAttempt("fxtwitter", "fetch_failed", url, str(last_error or "fetch failed"))
            finally:
                if was_probe and not probe_resolved:
                    self._primary_circuit.release_probe_if_aborted(was_probe=True)

        if not isinstance(results, list):
            return [], TimelineAttempt("fxtwitter", "parse_empty", attempt_url, "empty response")

        self.user_id_cache.learn_from_fxtwitter_results(normalized, results)
        candidates: list[TweetCandidate] = []
        target = normalized.lower()
        for item in results:
            if not isinstance(item, dict):
                continue
            candidate = candidate_from_fxtwitter(item)
            if candidate and candidate.author_username.lower() == target:
                candidates.append(candidate)

        status = "success" if candidates else "parse_empty"
        error = None if candidates else "no target-author posts"
        return candidates, TimelineAttempt("fxtwitter", status, attempt_url, error, len(candidates))

    def fetch_detail(self, username: str, tweet_id: str) -> dict[str, Any]:
        normalized = normalize_username(username)
        primary_error: Exception | None = None
        try:
            payload = self._get_json(f"{FXTWITTER_BASE_URL}/{normalized}/status/{tweet_id}")
            tweet = payload.get("tweet")
            if isinstance(tweet, dict) and tweet:
                return tweet
        except Exception as exc:
            primary_error = exc
        if self.detail_fallback is not None:
            try:
                fallback = self.detail_fallback(normalized, tweet_id)
                if isinstance(fallback, dict) and fallback:
                    return fallback
            except Exception:
                pass
        if primary_error is not None:
            raise primary_error
        return {}

    def _resolve_user_id_for_profile(self, normalized: str) -> str | None:
        user_id = self.user_id_cache.get(normalized)
        if user_id is not None:
            return user_id
        lookup = self.user_lookup.lookup(normalized)
        if lookup.status == "found" and lookup.user_id:
            self.user_id_cache.remember(normalized, lookup.user_id)
            return lookup.user_id
        return None

    def fetch_profile(self, username: str) -> dict[str, Any]:
        normalized = normalize_username(username)
        cache_key = normalized.casefold()
        with self._profile_cache_lock:
            cached = self._profile_cache.get(cache_key)
            if cached is not None:
                return dict(cached)

        profile_timeout = min(self.timeout_seconds, 5.0)
        prefer_id = self.timeline_mode == "id_with_replies" or (
            self.timeline_mode == "auto" and self._primary_circuit.is_open()
        )
        payload: dict[str, Any]
        if prefer_id and (user_id := self._resolve_user_id_for_profile(normalized)):
            payload = self._get_json(
                f"{FXTWITTER_BASE_URL}/2/profile/id:{user_id}",
                timeout_seconds=profile_timeout,
            )
        else:
            try:
                payload = self._get_json(
                    f"{FXTWITTER_BASE_URL}/2/profile/{normalized}",
                    timeout_seconds=profile_timeout,
                )
            except Exception as exc:
                status = extract_http_status(exc)
                if status in RETRYABLE_FXTWITTER_HTTP_STATUSES and (
                    user_id := self._resolve_user_id_for_profile(normalized)
                ):
                    payload = self._get_json(
                        f"{FXTWITTER_BASE_URL}/2/profile/id:{user_id}",
                        timeout_seconds=profile_timeout,
                    )
                else:
                    raise

        user = payload.get("user")
        if not isinstance(user, dict):
            return {}
        self.user_id_cache.learn_from_fxtwitter_user(normalized, user)
        with self._profile_cache_lock:
            self._profile_cache[cache_key] = dict(user)
        return dict(user)

    def collect_context_chain(
        self, detail: dict[str, Any], *, root_id: str, author_hint: str = "",
        raw_layers: list[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], str, str | None]:
        chain: list[dict[str, Any]] = []
        visited = {root_id}
        current = detail
        partial_error = None
        if has_context_reference(current) and _context_ref(current) is None:
            return chain, "partial", "context reference has no id"
        while ref := _context_ref(current):
            embedded, tweet_id, relation = ref
            if tweet_id in visited:
                return chain, "partial", f"context cycle at {tweet_id}"
            visited.add(tweet_id)
            author = embedded.get("author") if isinstance(embedded.get("author"), dict) else {}
            username = str(author.get("screen_name") or embedded.get("author_username") or "").strip().lstrip("@")
            if not username:
                url = str(embedded.get("url") or "")
                match = re.search(r"(?:x\.com|twitter\.com)/([A-Za-z0-9_]+)/status/" + re.escape(tweet_id), url)
                username = match.group(1) if match else ""
            if not username:
                current_author = current.get("author") if isinstance(current.get("author"), dict) else {}
                username = str(current_author.get("screen_name") or author_hint or "").strip().lstrip("@")
            if not username:
                return chain, "partial", f"context author missing for {tweet_id}"
            try:
                fetched = self.fetch_detail(username, tweet_id)
                if not fetched or str(fetched.get("id") or tweet_id) != tweet_id:
                    raise ValueError("context detail missing or id mismatch")
            except Exception as exc:
                if raw_layers is not None:
                    raw_layers.append({"id": tweet_id, "relation": relation, "embedded": embedded, "fetch_error": str(exc)})
                item = _context_item(embedded, tweet_id, relation)
                if item["text"]:
                    chain.append(item)
                partial_error = f"context {tweet_id}: {type(exc).__name__}: {exc}"
                if has_context_reference(embedded):
                    current = embedded
                    continue
                return chain, "partial", partial_error
            if raw_layers is not None:
                raw_layers.append({"id": tweet_id, "relation": relation, "detail": fetched})
            item = _context_item(fetched, tweet_id, relation)
            if not item["text"]:
                return chain, "partial", f"context text missing for {tweet_id}"
            item["text"] = replace_token_ca_tokens(item["text"], self._resolve_token_symbol)
            chain.append(item)
            current = fetched if has_context_reference(fetched) else embedded
            if has_context_reference(current) and _context_ref(current) is None:
                return chain, "partial", f"context reference has no id in {tweet_id}"
        return chain, "partial" if partial_error else "complete", partial_error

    def build_record(
        self,
        username: str,
        candidate: TweetCandidate,
        *,
        detail: dict[str, Any] | None = None,
        detail_error: str | None = None,
        context_chain: list[dict[str, Any]] | None = None,
        context_chain_status: str = "complete",
        context_chain_error: str | None = None,
        context_raw_layers: list[dict[str, Any]] | None = None,
    ) -> CaptureRecord:
        detail = detail or {}
        author = detail.get("author") if isinstance(detail.get("author"), dict) else {}
        post_text = _text(detail.get("text") or detail.get("raw_text")) or candidate.text
        articles = _find_articles(detail)
        if not articles:
            articles = _find_articles(candidate.raw_payload)
        text, article_titles = _compose_x_content(post_text, articles)
        text = replace_token_ca_tokens(text, self._resolve_token_symbol)
        created_at = parse_twitter_created_at(str(detail.get("created_at") or candidate.created_at_raw or ""))
        media_urls = _media_urls(detail) or list(candidate.media_urls)
        metadata: dict[str, Any] = {
            "source": candidate.source,
            "detail_fetched": bool(detail),
        }
        if articles:
            metadata["content_format"] = "x_post_with_article" if post_text else "x_article"
            metadata["article_count"] = len(articles)
            metadata["article_titles"] = article_titles
        if detail_error:
            metadata["detail_error"] = detail_error
        if context_chain:
            metadata["context_chain"] = context_chain
        if context_chain or context_chain_status != "complete":
            metadata["context_chain_status"] = context_chain_status
        if context_chain_error:
            metadata["context_chain_error"] = context_chain_error

        return CaptureRecord(
            platform="x",
            tweet_id=candidate.tweet_id,
            author_username=str(author.get("screen_name") or candidate.author_username).lstrip("@"),
            author_display_name=str(author.get("name") or candidate.author_display_name),
            url=str(detail.get("url") or f"https://x.com/{username}/status/{candidate.tweet_id}"),
            text=text,
            created_at=created_at,
            reply_count=_int(detail.get("replies") or candidate.reply_count),
            retweet_count=_int(detail.get("retweets") or detail.get("reposts") or candidate.retweet_count),
            like_count=_int(detail.get("likes") or candidate.like_count),
            bookmark_count=_int(detail.get("bookmarks") or candidate.bookmark_count),
            view_count=_int(detail.get("views") or candidate.view_count),
            media_urls=media_urls,
            metadata=metadata,
            raw_payload={
                "timeline": candidate.raw_payload,
                "detail": detail,
                **({"context_layers": context_raw_layers} if context_raw_layers else {}),
            },
        )
