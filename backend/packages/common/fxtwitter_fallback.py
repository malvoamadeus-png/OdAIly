from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import requests
from requests.adapters import HTTPAdapter

from packages.common.paths import get_paths


FXTWITTER_BASE_URL = "https://api.fxtwitter.com"
X_WEB_BEARER_TOKEN = (
    "Bearer AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D"
    "1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
)
X_GUEST_ACTIVATE_URL = "https://api.x.com/1.1/guest/activate.json"
X_USER_BY_SCREEN_NAME_URL = "https://api.x.com/graphql/AMIBMjtxEEATh4z8V9GtRg/UserByScreenName"
X_USER_BY_SCREEN_NAME_FEATURES: dict[str, bool] = {
    "hidden_profile_subscriptions_enabled": True,
    "rweb_tipjar_consumption_enabled": True,
    "responsive_web_graphql_exclude_directive_enabled": True,
    "verified_phone_label_enabled": False,
    "subscriptions_verification_info_is_identity_verified_enabled": True,
    "subscriptions_verification_info_verified_since_enabled": True,
    "highlights_tweets_tab_ui_enabled": True,
    "responsive_web_twitter_article_notes_tab_enabled": True,
    "subscriptions_feature_can_gift_premium": True,
    "creator_subscriptions_tweet_preview_api_enabled": True,
    "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
    "responsive_web_graphql_timeline_navigation_enabled": True,
}
X_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DIGITS_PATTERN = re.compile(r"^\d+$")
RETRYABLE_FXTWITTER_HTTP_STATUSES = frozenset({404, 500, 502, 503, 504})


def _clean_handle(value: Any) -> str:
    return str(value or "").strip().lstrip("@")


def _is_valid_user_id(value: Any) -> str | None:
    text = str(value or "").strip()
    return text if DIGITS_PATTERN.fullmatch(text) else None


def extract_http_status(exc: BaseException) -> int | None:
    if isinstance(exc, urllib.error.HTTPError):
        return int(exc.code)
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    return int(status) if isinstance(status, int) else None


def default_x_user_id_cache_path(component: str) -> Path | None:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    safe_component = re.sub(r"[^A-Za-z0-9_.-]+", "_", component).strip("_") or "default"
    return get_paths().runtime_dir / f"x_user_ids_{safe_component}.json"


class XUserIdCache:
    """Thread-safe screen_name -> numeric X rest_id cache with optional atomic JSON persistence."""

    def __init__(
        self,
        *,
        cache_path: Path | None = None,
        flush_interval_seconds: float = 30.0,
    ) -> None:
        self.cache_path = Path(cache_path) if cache_path is not None else None
        self.flush_interval_seconds = max(0.0, float(flush_interval_seconds))
        self._lock = threading.Lock()
        self._entries: dict[str, str] = {}
        self._dirty = False
        self._last_flush_monotonic = 0.0
        self._load()

    def _load(self) -> None:
        if self.cache_path is None or not self.cache_path.exists():
            return
        try:
            payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        loaded: dict[str, str] = {}
        for key, value in payload.items():
            handle = _clean_handle(key).casefold()
            uid = _is_valid_user_id(value)
            if handle and uid:
                loaded[handle] = uid
        self._entries = loaded

    def get(self, screen_name: str) -> str | None:
        key = _clean_handle(screen_name).casefold()
        if not key:
            return None
        with self._lock:
            return self._entries.get(key)

    def remember(self, screen_name: str, user_id: str) -> str | None:
        key = _clean_handle(screen_name).casefold()
        uid = _is_valid_user_id(user_id)
        if not key or not uid:
            return None
        with self._lock:
            if self._entries.get(key) != uid:
                self._entries[key] = uid
                self._dirty = True
                self._maybe_flush_locked()
        return uid

    def forget(self, screen_name: str) -> bool:
        key = _clean_handle(screen_name).casefold()
        if not key:
            return False
        with self._lock:
            if key in self._entries:
                del self._entries[key]
                self._dirty = True
                self._maybe_flush_locked()
                return True
        return False

    def _maybe_flush_locked(self) -> None:
        if self.cache_path is None or not self._dirty:
            return
        now = time.monotonic()
        if self.flush_interval_seconds > 0 and now - self._last_flush_monotonic < self.flush_interval_seconds:
            return
        self._write_locked(now)

    def flush(self) -> None:
        with self._lock:
            if self.cache_path is None or not self._dirty:
                return
            self._write_locked(time.monotonic())

    def _write_locked(self, now: float) -> None:
        if self.cache_path is None:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.cache_path.with_name(f".{self.cache_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp_path.write_text(json.dumps(self._entries, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
            os.replace(tmp_path, self.cache_path)
            self._dirty = False
            self._last_flush_monotonic = now
        except Exception:
            pass

    def learn_from_fxtwitter_user(self, screen_name: str, user: Any) -> str | None:
        if not isinstance(user, dict):
            return None
        uid = _is_valid_user_id(user.get("id") or user.get("rest_id"))
        if not uid:
            return None
        author_name = _clean_handle(user.get("screen_name"))
        target = _clean_handle(screen_name)
        if author_name and target and author_name.casefold() != target.casefold():
            return None
        return self.remember(target or author_name, uid)

    def learn_from_fxtwitter_results(self, screen_name: str, results: Sequence[Any]) -> str | None:
        target = _clean_handle(screen_name).casefold()
        if not target:
            return None
        for item in results:
            if not isinstance(item, dict):
                continue
            author = item.get("author")
            if not isinstance(author, dict):
                continue
            author_name = _clean_handle(author.get("screen_name")).casefold()
            if author_name != target:
                continue
            uid = _is_valid_user_id(author.get("id") or author.get("rest_id"))
            if uid:
                return self.remember(screen_name, uid)
        return None


@dataclass(frozen=True, slots=True)
class XUserLookupResult:
    status: Literal["found", "not_found", "unavailable"]
    user_id: str | None = None
    screen_name: str | None = None
    reason: str | None = None
    rate_limited: bool = False


def parse_user_by_screen_name_payload(payload: Any) -> XUserLookupResult:
    if not isinstance(payload, dict):
        return XUserLookupResult(status="unavailable", reason="invalid_json")
    data = payload.get("data")
    errors = payload.get("errors")
    if not isinstance(data, dict) or "user" not in data:
        return XUserLookupResult(status="unavailable", reason="missing_data_user")
    user_obj = data.get("user")
    if not isinstance(user_obj, dict):
        return XUserLookupResult(status="unavailable", reason="invalid_user_node")
    result = user_obj.get("result")
    if not user_obj or result is None:
        if errors:
            return XUserLookupResult(status="unavailable", reason="graphql_errors")
        return XUserLookupResult(status="not_found", reason="user_missing")
    if not isinstance(result, dict):
        return XUserLookupResult(status="unavailable", reason="invalid_result_node")

    typename = str(result.get("__typename") or "")
    if typename == "UserUnavailable":
        detail = str(result.get("reason") or result.get("message") or "user_unavailable").strip()
        return XUserLookupResult(status="not_found", reason=detail or "user_unavailable")

    rest_id = _is_valid_user_id(result.get("rest_id") or result.get("id"))
    if rest_id and (typename == "User" or isinstance(result.get("core"), dict) or isinstance(result.get("legacy"), dict)):
        core = result.get("core") if isinstance(result.get("core"), dict) else {}
        legacy = result.get("legacy") if isinstance(result.get("legacy"), dict) else {}
        resolved_name = _clean_handle(core.get("screen_name") or legacy.get("screen_name")) or None
        return XUserLookupResult(status="found", user_id=rest_id, screen_name=resolved_name)

    return XUserLookupResult(status="unavailable", reason="unexpected_user_shape")


class XAnonymousUserLookup:
    """Resolve X screen_name -> rest_id and verify account existence via anonymous guest UserByScreenName."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 5.0,
        guest_ttl_seconds: float = 720.0,
        result_cache_ttl_seconds: float = 60.0,
        rate_limit_cooldown_seconds: float = 60.0,
        user_agent: str = X_BROWSER_USER_AGENT,
    ) -> None:
        self.timeout_seconds = max(1.0, float(timeout_seconds))
        self.guest_ttl_seconds = max(30.0, float(guest_ttl_seconds))
        self.result_cache_ttl_seconds = max(0.0, float(result_cache_ttl_seconds))
        self.rate_limit_cooldown_seconds = max(5.0, float(rate_limit_cooldown_seconds))
        self.user_agent = user_agent
        self._guest_lock = threading.Lock()
        self._guest_token: str | None = None
        self._guest_expires_at = 0.0
        self._cooldown_until = 0.0
        self._result_lock = threading.Lock()
        self._result_cache: dict[str, tuple[float, XUserLookupResult]] = {}
        self._session_local = threading.local()
        self._sessions: list[requests.Session] = []
        self._sessions_lock = threading.Lock()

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

    def _invalidate_guest_token(self, expected: str | None = None, *, cooldown_seconds: float = 0.0) -> None:
        with self._guest_lock:
            if expected is None or self._guest_token == expected:
                self._guest_token = None
                self._guest_expires_at = 0.0
            if cooldown_seconds > 0:
                self._cooldown_until = max(self._cooldown_until, time.monotonic() + cooldown_seconds)

    def _get_guest_token(self, *, force_refresh: bool = False) -> str | None:
        now = time.monotonic()
        with self._guest_lock:
            if now < self._cooldown_until:
                return None
            if not force_refresh and self._guest_token and now < self._guest_expires_at:
                return self._guest_token
            try:
                response = self._get_session().post(
                    X_GUEST_ACTIVATE_URL,
                    headers={
                        "Authorization": X_WEB_BEARER_TOKEN,
                        "User-Agent": self.user_agent,
                    },
                    timeout=(min(3.0, self.timeout_seconds), self.timeout_seconds),
                )
            except Exception:
                return None
            if response.status_code == 429:
                self._cooldown_until = time.monotonic() + self.rate_limit_cooldown_seconds
                return None
            if response.status_code != 200:
                return None
            try:
                payload = response.json()
            except Exception:
                return None
            token = str(payload.get("guest_token") or "").strip() if isinstance(payload, dict) else ""
            if not token:
                return None
            self._guest_token = token
            self._guest_expires_at = time.monotonic() + self.guest_ttl_seconds
            return token

    def lookup(self, screen_name: str) -> XUserLookupResult:
        handle = _clean_handle(screen_name)
        if not handle:
            return XUserLookupResult(status="unavailable", reason="empty_handle")

        cache_key = handle.casefold()
        now = time.monotonic()
        if self.result_cache_ttl_seconds > 0:
            with self._result_lock:
                cached = self._result_cache.get(cache_key)
                if cached is not None and now < cached[0]:
                    return cached[1]

        result = self._lookup_remote(handle)
        if self.result_cache_ttl_seconds > 0 and result.status in {"not_found", "unavailable"}:
            with self._result_lock:
                self._result_cache[cache_key] = (time.monotonic() + self.result_cache_ttl_seconds, result)
                if len(self._result_cache) > 4096:
                    self._result_cache.clear()
        return result

    def _lookup_remote(self, handle: str) -> XUserLookupResult:
        variables = json.dumps({"screen_name": handle, "withSafetyModeUserFields": True}, separators=(",", ":"))
        features = json.dumps(X_USER_BY_SCREEN_NAME_FEATURES, separators=(",", ":"))
        url = (
            f"{X_USER_BY_SCREEN_NAME_URL}"
            f"?variables={urllib.parse.quote(variables)}"
            f"&features={urllib.parse.quote(features)}"
        )

        for attempt in range(2):
            token = self._get_guest_token(force_refresh=attempt > 0)
            if not token:
                return XUserLookupResult(status="unavailable", reason="guest_token_unavailable")
            try:
                response = self._get_session().get(
                    url,
                    headers={
                        "Authorization": X_WEB_BEARER_TOKEN,
                        "x-guest-token": token,
                        "x-twitter-active-user": "yes",
                        "User-Agent": self.user_agent,
                        "Accept": "application/json,text/plain,*/*",
                    },
                    timeout=(min(3.0, self.timeout_seconds), self.timeout_seconds),
                )
            except Exception as exc:
                return XUserLookupResult(status="unavailable", reason=f"request_error:{type(exc).__name__}")

            if response.status_code == 429:
                self._invalidate_guest_token(token, cooldown_seconds=self.rate_limit_cooldown_seconds)
                return XUserLookupResult(status="unavailable", reason="rate_limited", rate_limited=True)
            if response.status_code in {401, 403}:
                self._invalidate_guest_token(token)
                continue
            if response.status_code != 200:
                return XUserLookupResult(status="unavailable", reason=f"http_{response.status_code}")

            remaining = str(response.headers.get("x-rate-limit-remaining") or "").strip()
            if remaining == "0":
                self._invalidate_guest_token(token)

            try:
                payload = response.json()
            except Exception:
                return XUserLookupResult(status="unavailable", reason="invalid_json")
            return parse_user_by_screen_name_payload(payload)

        return XUserLookupResult(status="unavailable", reason="guest_auth_rejected")


def fxtwitter_reply_target_screen_name(item: dict[str, Any]) -> str:
    replying_to = item.get("replying_to")
    if isinstance(replying_to, dict):
        return _clean_handle(replying_to.get("screen_name"))
    if isinstance(replying_to, str):
        return _clean_handle(replying_to)
    if isinstance(replying_to, list):
        for entry in replying_to:
            name = _clean_handle(entry.get("screen_name") if isinstance(entry, dict) else entry)
            if name:
                return name
    status = item.get("replying_to_status")
    if isinstance(status, dict):
        author = status.get("author")
        if isinstance(author, dict):
            return _clean_handle(author.get("screen_name"))
    return ""


def filter_with_replies_results(
    results: Sequence[Any],
    *,
    screen_name: str,
    include_reposts: bool,
) -> list[dict[str, Any]]:
    """Keep target account's non-reply/self-thread posts (and optional pure reposts) from with_replies=1."""
    target = _clean_handle(screen_name).casefold()
    if not target:
        return []
    filtered: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        author = item.get("author") if isinstance(item.get("author"), dict) else {}
        author_handle = _clean_handle(author.get("screen_name")).casefold()
        reposted_by = item.get("reposted_by") if isinstance(item.get("reposted_by"), dict) else {}
        reposted_by_handle = _clean_handle(reposted_by.get("screen_name")).casefold()

        is_pure_repost = bool(reposted_by_handle == target and author_handle and author_handle != target)
        if is_pure_repost:
            if include_reposts:
                filtered.append(item)
            continue

        if author_handle != target:
            continue

        reply_target = fxtwitter_reply_target_screen_name(item).casefold()
        if reply_target and reply_target != target:
            continue

        filtered.append(item)
    return filtered


def _safe_non_404_error_text(exc: BaseException, fallback_status: int | None) -> str:
    if fallback_status == 404:
        return "upstream status 404"
    text = str(exc) or type(exc).__name__
    return re.sub(r"HTTP Error 404(?::\s*Not Found)?", "upstream status 404", text, flags=re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class TimelineFallbackResult:
    ok: bool
    results: list[dict[str, Any]]
    url: str
    raw_results: list[dict[str, Any]] = field(default_factory=list)
    error: Exception | None = None
    http_status: int | None = None
    confirmed_not_found: bool = False
    error_message: str | None = None
    user_id: str | None = None


class FxTwitterPrimaryCircuit:
    """Thread-safe circuit breaker that skips broken primary /2/profile/{handle}/statuses calls."""

    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        cooldown_seconds: float = 300.0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.failure_threshold = max(0, int(failure_threshold))
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._consecutive_failures = 0
        self._open_until = 0.0
        self._probe_in_flight = False

    def is_open(self) -> bool:
        if self.cooldown_seconds <= 0.0 or self.failure_threshold <= 0:
            return False
        with self._lock:
            return self._monotonic() < self._open_until

    def acquire_mode(self) -> Literal["primary", "probe", "bypass"]:
        if self.cooldown_seconds <= 0.0 or self.failure_threshold <= 0:
            return "primary"
        with self._lock:
            now = self._monotonic()
            if now < self._open_until:
                return "bypass"
            if self._open_until > 0.0:
                if self._probe_in_flight:
                    return "bypass"
                self._probe_in_flight = True
                return "probe"
            return "primary"

    def record_primary_success(self, *, was_probe: bool = False) -> bool:
        with self._lock:
            was_open = self._open_until > 0.0 or was_probe
            self._consecutive_failures = 0
            self._open_until = 0.0
            self._probe_in_flight = False
            return was_open

    def record_primary_failure(
        self,
        *,
        was_probe: bool = False,
        fallback_succeeded: bool = False,
    ) -> bool:
        with self._lock:
            if was_probe:
                self._probe_in_flight = False
                self._consecutive_failures = max(self._consecutive_failures + 1, self.failure_threshold)
                if self.cooldown_seconds > 0.0 and self.failure_threshold > 0:
                    self._open_until = self._monotonic() + self.cooldown_seconds
                    return True
                self._open_until = 0.0
                return False

            self._consecutive_failures += 1
            if (
                self.cooldown_seconds > 0.0
                and self.failure_threshold > 0
                and fallback_succeeded
                and self._consecutive_failures >= self.failure_threshold
            ):
                newly_opened = self._open_until <= 0.0
                self._open_until = self._monotonic() + self.cooldown_seconds
                return newly_opened
            return False

    def release_probe_if_aborted(self, *, was_probe: bool) -> None:
        if not was_probe:
            return
        with self._lock:
            self._probe_in_flight = False


def recover_fxtwitter_timeline(
    *,
    screen_name: str,
    count: int,
    primary_url: str,
    primary_error: Exception,
    primary_status: int | None,
    fetch_url: Callable[[str, dict[str, Any]], dict[str, Any]],
    user_id_cache: XUserIdCache,
    resolve_user: Callable[[str], XUserLookupResult],
    include_reposts: bool,
    base_url: str = FXTWITTER_BASE_URL,
    before_fallback_request: Callable[[], None] | None = None,
) -> TimelineFallbackResult:
    if primary_status not in RETRYABLE_FXTWITTER_HTTP_STATUSES:
        return TimelineFallbackResult(
            ok=False,
            results=[],
            url=primary_url,
            error=primary_error,
            http_status=primary_status,
            confirmed_not_found=False,
            error_message=str(primary_error),
        )

    normalized = _clean_handle(screen_name)
    cached_uid = user_id_cache.get(normalized)
    user_id = cached_uid
    verified_active = False
    lookup_result: XUserLookupResult | None = None

    if user_id is None:
        lookup_result = resolve_user(normalized)
        if lookup_result.status == "found" and lookup_result.user_id:
            user_id = lookup_result.user_id
            user_id_cache.remember(normalized, user_id)
            verified_active = True
        elif lookup_result.status == "not_found" and primary_status == 404:
            user_id_cache.forget(normalized)
            return TimelineFallbackResult(
                ok=False,
                results=[],
                url=primary_url,
                error=primary_error,
                http_status=404,
                confirmed_not_found=True,
                error_message=str(primary_error),
            )

    if user_id:
        fallback_url = f"{base_url.rstrip('/')}/2/profile/id:{user_id}/statuses"
    elif primary_status >= 500:
        fallback_url = f"{base_url.rstrip('/')}/2/profile/{normalized}/statuses"
    else:
        reason = lookup_result.reason if lookup_result and lookup_result.reason else "lookup unavailable"
        return TimelineFallbackResult(
            ok=False,
            results=[],
            url=primary_url,
            error=primary_error,
            http_status=502,
            confirmed_not_found=False,
            error_message=f"FXTwitter upstream returned 404 (unverified by X: {reason})",
        )

    try:
        if before_fallback_request is not None:
            before_fallback_request()
        payload = fetch_url(
            fallback_url,
            {"count": max(1, min(int(count), 100)), "with_replies": 1},
        )
        payload_code = payload.get("code") if isinstance(payload, dict) else None
        raw_results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(raw_results, list) or (
            isinstance(payload_code, int) and payload_code in RETRYABLE_FXTWITTER_HTTP_STATUSES and not raw_results
        ):
            raise ValueError(f"FXTwitter fallback returned invalid timeline response (code={payload_code!r})")
        learned_id = user_id_cache.learn_from_fxtwitter_results(normalized, raw_results) or user_id
        filtered = filter_with_replies_results(
            raw_results,
            screen_name=normalized,
            include_reposts=include_reposts,
        )
        return TimelineFallbackResult(
            ok=True,
            results=filtered,
            url=fallback_url,
            raw_results=[item for item in raw_results if isinstance(item, dict)],
            user_id=learned_id,
        )
    except Exception as fb_exc:
        fb_status = extract_http_status(fb_exc)
        if primary_status == 404 and cached_uid is not None and not verified_active:
            lookup_result = resolve_user(normalized)
            if lookup_result.status == "found" and lookup_result.user_id:
                user_id_cache.remember(normalized, lookup_result.user_id)
                verified_active = True
                user_id = lookup_result.user_id
            elif lookup_result.status == "not_found":
                user_id_cache.forget(normalized)
                return TimelineFallbackResult(
                    ok=False,
                    results=[],
                    url=fallback_url,
                    error=primary_error,
                    http_status=404,
                    confirmed_not_found=True,
                    error_message=str(primary_error),
                )

        if fb_status == 429:
            return TimelineFallbackResult(
                ok=False,
                results=[],
                url=fallback_url,
                error=fb_exc,
                http_status=429,
                confirmed_not_found=False,
                error_message=str(fb_exc),
                user_id=user_id,
            )

        if primary_status == 404:
            effective_status = fb_status if (fb_status is not None and fb_status != 404) else 502
            status_note = "X account verified active" if (verified_active or cached_uid) else "X check unavailable"
            return TimelineFallbackResult(
                ok=False,
                results=[],
                url=fallback_url,
                error=fb_exc,
                http_status=effective_status,
                confirmed_not_found=False,
                error_message=(
                    f"FXTwitter upstream returned 404 ({status_note}); "
                    f"with_replies fallback failed: {_safe_non_404_error_text(fb_exc, fb_status)}"
                ),
                user_id=user_id,
            )

        effective_status = fb_status if (fb_status is not None and fb_status != 404) else (primary_status or 502)
        return TimelineFallbackResult(
            ok=False,
            results=[],
            url=fallback_url,
            error=fb_exc,
            http_status=effective_status,
            confirmed_not_found=False,
            error_message=str(fb_exc),
            user_id=user_id,
        )
