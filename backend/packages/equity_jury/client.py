"""Fail-open HTTP client for the loopback equity jury server."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

VALID_JURY_MODES = {"off", "shadow", "active"}
DEFAULT_EQUITY_JURY_URL = "http://127.0.0.1:8789"
DEFAULT_EQUITY_JURY_THRESHOLD = 0.75


def get_jury_mode() -> str:
    raw = (os.getenv("ODAILY_EQUITY_JURY_MODE") or "off").strip().lower()
    return raw if raw in VALID_JURY_MODES else "off"


def get_jury_url() -> str:
    return (os.getenv("ODAILY_EQUITY_JURY_URL") or DEFAULT_EQUITY_JURY_URL).strip().rstrip("/")


def get_jury_timeout_seconds() -> float:
    raw = (os.getenv("ODAILY_EQUITY_JURY_TIMEOUT_SECONDS") or "8.0").strip()
    try:
        return max(0.05, min(30.0, float(raw)))
    except ValueError:
        return 8.0


def get_jury_threshold() -> float:
    raw = (os.getenv("ODAILY_EQUITY_JURY_THRESHOLD") or str(DEFAULT_EQUITY_JURY_THRESHOLD)).strip()
    try:
        return max(0.0, min(1.0, float(raw)))
    except ValueError:
        return DEFAULT_EQUITY_JURY_THRESHOLD


def score_remote(
    *,
    title: str,
    content: str = "",
    threshold: float | None = None,
    url: str | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any] | None:
    """Call local equity jury loopback server. Returns None on any error so callers fail open."""
    endpoint = f"{(url or get_jury_url()).rstrip('/')}/score"
    payload: dict[str, Any] = {
        "title": title,
        "content": content,
        "threshold": get_jury_threshold() if threshold is None else float(threshold),
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    eff_timeout = get_jury_timeout_seconds() if timeout_seconds is None else float(timeout_seconds)
    try:
        with urllib.request.urlopen(req, timeout=eff_timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
        if not isinstance(data, dict) or "heat" not in data:
            return None
        return data
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"[odaily] equity jury fallback error={type(exc).__name__}: {exc}")
        return None
