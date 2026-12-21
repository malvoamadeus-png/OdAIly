"""Fail-open HTTP client + cascade decision helpers for local distilled classifiers."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

VALID_MODES = {"off", "cascade", "local"}
BLOOMBERG_CATEGORY_ORDER = ("crypto", "trump", "ai")


def get_mode(env_name: str, *, default: str = "off") -> str:
    raw = (os.getenv(env_name) or default).strip().lower()
    return raw if raw in VALID_MODES else default


def get_server_url() -> str:
    return (os.getenv("ODAILY_LOCAL_CLASSIFIER_URL") or "http://127.0.0.1:8788").strip().rstrip("/")


def get_timeout_seconds() -> float:
    raw = (os.getenv("ODAILY_LOCAL_CLASSIFIER_TIMEOUT_SECONDS") or "0.5").strip()
    try:
        return max(0.05, min(5.0, float(raw)))
    except ValueError:
        return 0.5


def predict_remote(task: str, record: dict[str, Any]) -> dict[str, Any] | None:
    """Call local loopback classifier. Returns None on any failure so callers fail open to LLM."""
    url = f"{get_server_url()}/predict"
    body = json.dumps({"task": task, "record": record}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=get_timeout_seconds()) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read().decode("utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("probs"), dict):
            return None
        return payload
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"[odaily] local classifier fallback task={task} error={type(exc).__name__}: {exc}")
        return None


def _pick_best(probs: dict[str, float], candidates: list[str]) -> tuple[str, float]:
    best_cls = candidates[0]
    best_p = float(probs.get(best_cls, 0.0))
    for cls in candidates[1:]:
        p = float(probs.get(cls, 0.0))
        if p > best_p:
            best_cls, best_p = cls, p
    return best_cls, best_p


def decide_alert_domain(
    prediction: dict[str, Any],
    *,
    mode: str,
) -> tuple[str, str] | None:
    """Return (route, discard_reason) for ordinary external media alerts, or None to fall back to LLM."""
    probs = prediction.get("probs") or {}
    thr = prediction.get("thresholds") or {}
    p_crypto = float(probs.get("crypto", 0.0))
    if mode == "local":
        cut = float(thr.get("local_cut", 0.5))
        if p_crypto >= cut:
            return "crypto", "none"
        return "discard", "market_analysis" if float(probs.get("market_analysis", 0.0)) > float(probs.get("non_crypto", 0.0)) else "non_crypto"
    if mode == "cascade":
        keep_thr = float(thr.get("keep_high", 0.85))
        disc_thr = float(thr.get("discard_low", 0.10))
        if p_crypto >= keep_thr:
            return "crypto", "none"
        if p_crypto <= disc_thr:
            return "discard", "market_analysis" if float(probs.get("market_analysis", 0.0)) > float(probs.get("non_crypto", 0.0)) else "non_crypto"
        return None
    return None


def decide_alert_bloomberg(
    prediction: dict[str, Any],
    *,
    mode: str,
) -> tuple[bool, tuple[str, ...]] | None:
    """Return (eligible, categories) for Bloomberg alerts, or None to fall back to LLM."""
    probs = prediction.get("probs") or {}
    thr = prediction.get("thresholds") or {}
    cats: list[str] = []
    if mode == "local":
        cuts = thr.get("local_cuts") or {}
        for cat in BLOOMBERG_CATEGORY_ORDER:
            if float(probs.get(cat, 0.0)) >= float(cuts.get(cat, 0.5)):
                cats.append(cat)
        return bool(cats), tuple(cats)
    if mode == "cascade":
        highs = thr.get("pos_high") or {}
        lows = thr.get("neg_low") or {}
        for cat in BLOOMBERG_CATEGORY_ORDER:
            p = float(probs.get(cat, 0.0))
            hi = float(highs.get(cat, 0.85))
            lo = float(lows.get(cat, 0.10))
            if p >= hi:
                cats.append(cat)
            elif p <= lo:
                continue
            else:
                return None
        return bool(cats), tuple(cats)
    return None


def decide_judge(
    prediction: dict[str, Any],
    *,
    mode: str,
    keep_routes: list[str],
    default_discard_type: str = "daily_chatter",
) -> tuple[str, str] | None:
    """Return (route, discard_type) for judge tasks, or None to fall back to LLM."""
    probs = prediction.get("probs") or {}
    thr = prediction.get("thresholds") or {}
    p_discard = float(probs.get("discard", 0.0))
    p_keep = 1.0 - p_discard
    if mode == "local":
        keep_cut = float(thr.get("keep_cut", 0.5))
        if p_keep >= keep_cut:
            best_route, _ = _pick_best(probs, keep_routes)
            return best_route, "none"
        return "discard", default_discard_type
    if mode == "cascade":
        disc_thr = float(thr.get("discard_high", 0.92))
        keep_thr = float(thr.get("keep_high", 0.85))
        route_min = float(thr.get("route_min", 0.65))
        if p_discard >= disc_thr:
            return "discard", default_discard_type
        if p_keep >= keep_thr:
            # Renormalize route probabilities among keep routes.
            keep_sum = sum(max(0.0, float(probs.get(r, 0.0))) for r in keep_routes)
            if len(keep_routes) == 1:
                return keep_routes[0], "none"
            if keep_sum > 0:
                best_route, best_raw = _pick_best(probs, keep_routes)
                if (best_raw / keep_sum) >= route_min:
                    return best_route, "none"
        return None
    return None


def decide_mixed_crypto(
    prediction: dict[str, Any],
    *,
    mode: str,
    crypto_threshold: float | None = None,
) -> tuple[bool, str] | None:
    """Return (is_crypto, reason) for mixed-source binary routing via alert_domain, or None to fall back."""
    probs = prediction.get("probs") or {}
    thr = prediction.get("thresholds") or {}
    p_crypto = float(probs.get("crypto", 0.0))
    cut = float(0.55 if crypto_threshold is None else crypto_threshold)
    if mode == "local":
        if p_crypto >= cut:
            return True, f"local_kd alert_domain crypto (p={p_crypto:.3f} >= {cut:.2f})"
        return False, f"local_kd alert_domain non_crypto (p={p_crypto:.3f} < {cut:.2f})"
    if mode == "cascade":
        keep_high = float(thr.get("keep_high", 0.76))
        discard_low = float(thr.get("discard_low", 0.10))
        if p_crypto >= keep_high:
            return True, f"local_kd alert_domain crypto (p={p_crypto:.3f} >= {keep_high:.2f})"
        if p_crypto <= discard_low:
            return False, f"local_kd alert_domain non_crypto (p={p_crypto:.3f} <= {discard_low:.2f})"
        return None
    return None


def build_local_raw_output(
    *,
    prediction: dict[str, Any],
    mode: str,
    payload: dict[str, Any],
) -> str:
    merged = {
        **payload,
        "_local_kd": {
            "mode": mode,
            "task": prediction.get("task"),
            "model_version": prediction.get("model_version"),
            "latency_ms": prediction.get("latency_ms"),
            "probs": prediction.get("probs"),
        },
    }
    return json.dumps(merged, ensure_ascii=False)
