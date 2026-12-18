from __future__ import annotations

import concurrent.futures
import json
import os
import random
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

import requests

DEFAULT_PROXY_POOL_URL = "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/all/data.txt"
DEFAULT_PROXY_POOL_REFRESH_SECONDS = 1800.0
DEFAULT_PROXY_COOLDOWN_SECONDS = 120.0
DEFAULT_PROBE_URL = "https://www.gstatic.com/generate_204"
SUPPORTED_PROTOCOLS = ("http://", "https://", "socks5://", "socks5h://", "socks4://")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def has_socks_support() -> bool:
    try:
        import socks  # noqa: F401
        return True
    except ImportError:
        return False


def normalize_proxy_url(raw: str, *, allow_socks: bool | None = None) -> str | None:
    line = raw.strip()
    if not line or line.startswith("#"):
        return None
    lower = line.lower()
    if not lower.startswith(SUPPORTED_PROTOCOLS):
        return None
    socks_ok = has_socks_support() if allow_socks is None else allow_socks
    if lower.startswith(("socks5://", "socks5h://", "socks4://")):
        if not socks_ok:
            return None
        if lower.startswith("socks5://"):
            return "socks5h://" + line[len("socks5://") :]
    return line


@dataclass(slots=True)
class ProxyEntry:
    url: str
    success_count: int = 0
    failure_count: int = 0
    consecutive_failures: int = 0
    cooldown_until_monotonic: float = 0.0
    last_used_at: float = 0.0


@dataclass(frozen=True, slots=True)
class ProxyPoolStatus:
    source_url: str
    total_count: int
    healthy_count: int
    refresh_interval_seconds: int
    last_refreshed_at: datetime | None
    last_refresh_error: str | None


class _CurlResponse:
    def __init__(self, status_code: int, text: str, url: str) -> None:
        self.status_code = status_code
        self.text = text
        self.url = url
        self.encoding: str | None = "utf-8"

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Client/Server Error for url: {self.url}", response=self)

    def json(self) -> Any:
        return json.loads(self.text)


def _curl_http_get(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 8.0,
    proxies: dict[str, str] | None = None,
) -> _CurlResponse:
    proxy_url = (proxies or {}).get("https") or (proxies or {}).get("http")
    total_timeout = max(3, min(int(round(timeout)), 10))
    connect_timeout = max(2, min(total_timeout - 1, 4))
    cmd = [
        "curl",
        "-sS",
        "-L",
        "--connect-timeout",
        str(connect_timeout),
        "--max-time",
        str(total_timeout),
        "-w",
        "\n__ODAILY_HTTP_CODE__:%{http_code}",
    ]
    if proxy_url:
        cmd += ["-x", proxy_url]
    for k, v in (headers or {}).items():
        cmd += ["-H", f"{k}: {v}"]
    cmd.append(url)
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=total_timeout + 2)
    if proc.returncode != 0:
        raise RuntimeError(f"curl failed rc={proc.returncode}: {proc.stderr.strip()[:200]}")
    marker = "\n__ODAILY_HTTP_CODE__:"
    if marker not in proc.stdout:
        raise RuntimeError("curl output missing status code")
    body, code_str = proc.stdout.rsplit(marker, 1)
    status_code = int(code_str.strip() or "0")
    return _CurlResponse(status_code=status_code, text=body, url=url)


class ProxyPool:
    """Auto-updating proxy IP pool backed by proxifly/free-proxy-list."""

    def __init__(
        self,
        *,
        source_url: str | None = None,
        refresh_interval_seconds: float | None = None,
        fetch_timeout_seconds: float = 15.0,
        cooldown_seconds: float = DEFAULT_PROXY_COOLDOWN_SECONDS,
        list_fetcher: Callable[[str, float], str] | None = None,
        http_get: Callable[..., requests.Response] | None = None,
        allow_socks: bool | None = None,
        probe_url: str = DEFAULT_PROBE_URL,
        probe_batch_size: int = 100,
        probe_target_live: int = 6,
        probe_workers: int = 25,
        probe_timeout_seconds: float = 4.0,
    ) -> None:
        self.source_url = (
            source_url
            or os.environ.get("ODAILY_PROXY_POOL_URL", "").strip()
            or DEFAULT_PROXY_POOL_URL
        )
        env_refresh = os.environ.get("ODAILY_PROXY_POOL_REFRESH_SECONDS", "").strip()
        if refresh_interval_seconds is not None:
            self.refresh_interval_seconds = max(60.0, float(refresh_interval_seconds))
        elif env_refresh:
            self.refresh_interval_seconds = max(60.0, float(env_refresh))
        else:
            self.refresh_interval_seconds = DEFAULT_PROXY_POOL_REFRESH_SECONDS
        self.fetch_timeout_seconds = max(3.0, float(fetch_timeout_seconds))
        self.cooldown_seconds = max(10.0, float(cooldown_seconds))
        self._list_fetcher = list_fetcher or self._default_fetch_list
        self._http_get = http_get or _curl_http_get
        self._allow_socks = has_socks_support() if allow_socks is None else allow_socks
        self.probe_url = probe_url
        self.probe_batch_size = max(1, int(probe_batch_size))
        self.probe_target_live = max(1, int(probe_target_live))
        self.probe_workers = max(1, int(probe_workers))
        self.probe_timeout_seconds = max(1.5, float(probe_timeout_seconds))
        self._lock = threading.Lock()
        self._entries: dict[str, ProxyEntry] = {}
        self._last_refreshed_monotonic: float | None = None
        self._last_refreshed_at: datetime | None = None
        self._last_refresh_error: str | None = None

    @staticmethod
    def _default_fetch_list(url: str, timeout_seconds: float) -> str:
        response = requests.get(url, timeout=timeout_seconds)
        response.raise_for_status()
        return response.text

    def ensure_fresh(self, *, force: bool = False) -> bool:
        now = time.monotonic()
        with self._lock:
            if not force and self._last_refreshed_monotonic is not None:
                if (now - self._last_refreshed_monotonic) < self.refresh_interval_seconds and self._entries:
                    return False
        try:
            payload = self._list_fetcher(self.source_url, self.fetch_timeout_seconds)
            parsed = self._parse_proxy_list(payload)
            with self._lock:
                new_entries: dict[str, ProxyEntry] = {}
                for proxy_url in parsed:
                    existing = self._entries.get(proxy_url)
                    new_entries[proxy_url] = existing if existing is not None else ProxyEntry(url=proxy_url)
                if new_entries:
                    self._entries = new_entries
                self._last_refreshed_monotonic = time.monotonic()
                self._last_refreshed_at = _utc_now()
                self._last_refresh_error = None if new_entries else "proxy list is empty"
            return bool(new_entries)
        except Exception as exc:
            with self._lock:
                self._last_refreshed_monotonic = time.monotonic()
                self._last_refresh_error = str(exc)[:500]
            return False

    def _parse_proxy_list(self, payload: str) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for raw_line in payload.splitlines():
            normalized = normalize_proxy_url(raw_line, allow_socks=self._allow_socks)
            if normalized and normalized not in seen:
                seen.add(normalized)
                result.append(normalized)
        return result

    def _probe_live_candidates(self, *, probe_url: str | None = None) -> list[str]:
        now = time.monotonic()
        with self._lock:
            pool_candidates = [
                entry.url
                for entry in self._entries.values()
                if entry.cooldown_until_monotonic <= now and entry.success_count == 0
            ]
        if not pool_candidates:
            return []
        random.shuffle(pool_candidates)
        batch = pool_candidates[: self.probe_batch_size]
        target_url = probe_url or self.probe_url

        def _probe_one(proxy_url: str) -> str | None:
            try:
                resp = self._http_get(
                    target_url,
                    timeout=self.probe_timeout_seconds,
                    proxies={"http": proxy_url, "https": proxy_url},
                )
                resp.raise_for_status()
                return proxy_url
            except Exception:
                return None

        live: list[str] = []
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=self.probe_workers)
        try:
            futures = {executor.submit(_probe_one, p): p for p in batch}
            for fut in concurrent.futures.as_completed(futures):
                proxy_url = futures[fut]
                ok = fut.result()
                if ok:
                    self.mark_success(ok)
                    live.append(ok)
                    if len(live) >= self.probe_target_live:
                        break
                else:
                    self.mark_failure(proxy_url)
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
        return live

    def select_candidates(self, *, limit: int = 8, probe_url: str | None = None) -> list[str]:
        self.ensure_fresh()
        now = time.monotonic()
        with self._lock:
            has_proven = any(
                entry.success_count > 0 and entry.cooldown_until_monotonic <= now
                for entry in self._entries.values()
            )
        if not has_proven:
            self._probe_live_candidates(probe_url=probe_url)
        now = time.monotonic()
        with self._lock:
            available = [
                entry
                for entry in self._entries.values()
                if entry.cooldown_until_monotonic <= now
            ]
            if not available:
                available = list(self._entries.values())
            proven = [e for e in available if e.success_count > 0]
            unproven = [e for e in available if e.success_count == 0]
            proven.sort(key=lambda e: (-e.success_count, e.failure_count, e.last_used_at))
            random.shuffle(unproven)
            ordered = proven + unproven
            return [entry.url for entry in ordered[: max(1, limit)]]

    def mark_success(self, proxy_url: str) -> None:
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(proxy_url)
            if entry is None:
                entry = ProxyEntry(url=proxy_url)
                self._entries[proxy_url] = entry
            entry.success_count += 1
            entry.consecutive_failures = 0
            entry.cooldown_until_monotonic = 0.0
            entry.last_used_at = now

    def mark_failure(self, proxy_url: str) -> None:
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(proxy_url)
            if entry is None:
                entry = ProxyEntry(url=proxy_url)
                self._entries[proxy_url] = entry
            entry.failure_count += 1
            entry.consecutive_failures += 1
            multiplier = min(entry.consecutive_failures, 10)
            entry.cooldown_until_monotonic = now + self.cooldown_seconds * multiplier
            entry.last_used_at = now

    def get_status(self) -> ProxyPoolStatus:
        now = time.monotonic()
        with self._lock:
            total = len(self._entries)
            healthy = sum(1 for e in self._entries.values() if e.cooldown_until_monotonic <= now)
            return ProxyPoolStatus(
                source_url=self.source_url,
                total_count=total,
                healthy_count=healthy,
                refresh_interval_seconds=int(self.refresh_interval_seconds),
                last_refreshed_at=self._last_refreshed_at,
                last_refresh_error=self._last_refresh_error,
            )

    def request_get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout_seconds: float = 8.0,
        max_proxies: int = 5,
    ) -> tuple[Any, str]:
        candidates = self.select_candidates(limit=max_proxies, probe_url=url)
        if not candidates:
            raise RuntimeError("proxy pool has no available proxies")
        last_error: Exception | None = None
        proxy_timeout = min(max(4.0, float(timeout_seconds)), 8.0)
        for proxy_url in candidates:
            try:
                response = self._http_get(
                    url,
                    headers=headers,
                    timeout=proxy_timeout,
                    proxies={"http": proxy_url, "https": proxy_url},
                )
                response.raise_for_status()
                self.mark_success(proxy_url)
                return response, proxy_url
            except Exception as exc:
                self.mark_failure(proxy_url)
                last_error = exc
        raise RuntimeError(f"all {len(candidates)} proxies failed for url={url}: {last_error}") from last_error


_DEFAULT_PROXY_POOL: ProxyPool | None = None
_DEFAULT_POOL_LOCK = threading.Lock()


def get_default_proxy_pool() -> ProxyPool:
    global _DEFAULT_PROXY_POOL
    with _DEFAULT_POOL_LOCK:
        if _DEFAULT_PROXY_POOL is None:
            _DEFAULT_PROXY_POOL = ProxyPool()
        return _DEFAULT_PROXY_POOL
