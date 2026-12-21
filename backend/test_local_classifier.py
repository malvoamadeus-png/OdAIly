from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from packages.local_classifier.client import (
    build_local_raw_output,
    decide_alert_bloomberg,
    decide_alert_domain,
    decide_judge,
    decide_mixed_crypto,
    get_mode,
    predict_remote,
)
from packages.local_classifier.features import (
    META_FEATURE_NAMES,
    build_model_text,
    compute_tfidf_dot,
    extract_meta_features,
    tokenize_for_tfidf,
)


def test_features_alignment_and_dimensions() -> None:
    rec = {
        "source": "x",
        "site_key": "",
        "author": "whale_alert",
        "title": "BTC ETF sees $500M inflow",
        "content": "比特币现货ETF净流入5亿美元，0x1234567890abcdef",
        "source_url": "https://x.com/whale_alert/status/123",
    }
    text = build_model_text(rec)
    assert "BTC ETF" in text
    meta = extract_meta_features(rec)
    assert meta.shape == (len(META_FEATURE_NAMES),)
    assert meta.dtype == np.float32
    tokens = tokenize_for_tfidf(rec)
    assert "__src:x" in tokens
    assert "__dom:x.com" in tokens
    vocab = {"btc": 0, "比特币": 1}
    idf = np.asarray([1.5, 2.0], dtype=np.float32)
    w = np.asarray([[1.0, 2.0], [-1.0, 0.5]], dtype=np.float32)
    out = compute_tfidf_dot(tokens, vocab, idf, w)
    assert out.shape == (2,)
    assert np.isfinite(out).all()


def test_decide_alert_domain_modes() -> None:
    pred_hi = {"probs": {"crypto": 0.92, "non_crypto": 0.06, "market_analysis": 0.02}, "thresholds": {"local_cut": 0.5, "keep_high": 0.85, "discard_low": 0.12}}
    pred_lo = {"probs": {"crypto": 0.05, "non_crypto": 0.2, "market_analysis": 0.75}, "thresholds": {"local_cut": 0.5, "keep_high": 0.85, "discard_low": 0.12}}
    pred_mid = {"probs": {"crypto": 0.55, "non_crypto": 0.40, "market_analysis": 0.05}, "thresholds": {"local_cut": 0.5, "keep_high": 0.85, "discard_low": 0.12}}
    assert decide_alert_domain(pred_hi, mode="cascade") == ("crypto", "none")
    assert decide_alert_domain(pred_lo, mode="cascade") == ("discard", "market_analysis")
    assert decide_alert_domain(pred_mid, mode="cascade") is None
    assert decide_alert_domain(pred_mid, mode="local") == ("crypto", "none")


def test_decide_alert_bloomberg_modes() -> None:
    thr = {
        "local_cuts": {"crypto": 0.5, "trump": 0.5, "ai": 0.5},
        "pos_high": {"crypto": 0.8, "trump": 0.8, "ai": 0.8},
        "neg_low": {"crypto": 0.1, "trump": 0.1, "ai": 0.1},
    }
    p_hit = {"probs": {"crypto": 0.91, "trump": 0.02, "ai": 0.88}, "thresholds": thr}
    p_miss = {"probs": {"crypto": 0.01, "trump": 0.03, "ai": 0.04}, "thresholds": thr}
    p_gray = {"probs": {"crypto": 0.91, "trump": 0.40, "ai": 0.02}, "thresholds": thr}
    assert decide_alert_bloomberg(p_hit, mode="cascade") == (True, ("crypto", "ai"))
    assert decide_alert_bloomberg(p_miss, mode="cascade") == (False, ())
    assert decide_alert_bloomberg(p_gray, mode="cascade") is None
    assert decide_alert_bloomberg(p_gray, mode="local") == (True, ("crypto",))


def test_decide_judge_cascade_and_local() -> None:
    thr = {"keep_cut": 0.45, "keep_high": 0.8, "discard_high": 0.92, "route_min": 0.65}
    p_disc = {"probs": {"discard": 0.96, "funding": 0.01, "onchain": 0.01, "regular": 0.02}, "thresholds": thr}
    p_keep = {"probs": {"discard": 0.05, "funding": 0.80, "onchain": 0.05, "regular": 0.10}, "thresholds": thr}
    p_ambig_route = {"probs": {"discard": 0.05, "funding": 0.48, "onchain": 0.02, "regular": 0.45}, "thresholds": thr}
    assert decide_judge(p_disc, mode="cascade", keep_routes=["regular", "onchain", "funding"]) == ("discard", "daily_chatter")
    assert decide_judge(p_keep, mode="cascade", keep_routes=["regular", "onchain", "funding"]) == ("funding", "none")
    assert decide_judge(p_ambig_route, mode="cascade", keep_routes=["regular", "onchain", "funding"]) is None
    assert decide_judge(p_ambig_route, mode="local", keep_routes=["regular", "onchain", "funding"]) == ("funding", "none")


def test_predict_remote_fails_open_and_raw_output() -> None:
    with patch.dict("os.environ", {"ODAILY_LOCAL_CLASSIFIER_URL": "http://127.0.0.1:19999", "ODAILY_LOCAL_CLASSIFIER_TIMEOUT_SECONDS": "0.1"}):
        assert predict_remote("alert_domain", {"title": "x"}) is None
    with patch.dict("os.environ", {"ODAILY_LOCAL_JUDGE_MODE": "cascade"}):
        assert get_mode("ODAILY_LOCAL_JUDGE_MODE") == "cascade"
    with patch.dict("os.environ", {"ODAILY_LOCAL_JUDGE_MODE": "bogus"}):
        assert get_mode("ODAILY_LOCAL_JUDGE_MODE") == "off"
    raw = build_local_raw_output(
        prediction={"task": "alert_domain", "model_version": "v1", "latency_ms": 2.3, "probs": {"crypto": 0.9}},
        mode="cascade",
        payload={"route": "crypto", "discard_reason": "none"},
    )
    parsed = json.loads(raw)
    assert parsed["route"] == "crypto"
    assert parsed["_local_kd"]["model_version"] == "v1"


def test_decide_mixed_crypto_modes() -> None:
    thr = {"keep_high": 0.76, "discard_low": 0.10}
    p_at_cut = {"probs": {"crypto": 0.55}, "thresholds": thr}
    p_below_cut = {"probs": {"crypto": 0.549}, "thresholds": thr}
    p_high = {"probs": {"crypto": 0.988}, "thresholds": thr}
    p_low = {"probs": {"crypto": 0.089}, "thresholds": thr}

    assert decide_mixed_crypto(p_at_cut, mode="local")[0] is True
    assert decide_mixed_crypto(p_below_cut, mode="local")[0] is False
    assert decide_mixed_crypto(p_below_cut, mode="local", crypto_threshold=0.50)[0] is True

    assert decide_mixed_crypto(p_high, mode="cascade")[0] is True
    assert decide_mixed_crypto(p_low, mode="cascade")[0] is False
    assert decide_mixed_crypto(p_at_cut, mode="cascade") is None

    assert decide_mixed_crypto(p_high, mode="off") is None


if __name__ == "__main__":
    test_features_alignment_and_dimensions()
    test_decide_alert_domain_modes()
    test_decide_alert_bloomberg_modes()
    test_decide_judge_cascade_and_local()
    test_decide_mixed_crypto_modes()
    test_predict_remote_fails_open_and_raw_output()
    print("ALL local_classifier tests PASSED")
