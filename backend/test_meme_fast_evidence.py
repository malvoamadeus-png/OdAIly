from __future__ import annotations

import os
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

from packages.meme_scanner import fast_evidence, token_social


ADDRESS = "0x" + "a" * 40


def source_result(source: str, *, status: str, evidence=None, contexts=None, code: str = ""):
    return {
        "evidence": evidence or [],
        "contexts": contexts or [],
        "diagnostic": {
            "stage": f"{source}_collection",
            "status": status,
            "code": code,
            "itemCount": len(evidence or []),
            "durationMs": 1,
        },
    }


def test_local_adapter_uses_only_telegram_and_gmgn():
    telegram = source_result(
        "telegram",
        status="success",
        evidence=[
            {
                "id": "telegram:1",
                "source": "telegram",
                "statement": f"CA {ADDRESS} has a concrete meme angle",
                "observedAt": "2026-09-01T00:00:00Z",
                "url": "https://t.me/test/1",
                "metadata": {"messageId": 1},
            }
        ],
        contexts=[{"chat_title": "test", "context": []}],
    )
    adapter = fast_evidence.LocalFastEvidenceAdapter()

    with patch.object(fast_evidence, "_collect_telegram", return_value=telegram), patch.object(
        fast_evidence, "_collect_token_social", return_value=source_result("token_social", status="empty")
    ), patch.object(fast_evidence, "_collect_gmgn_narrative", return_value=source_result("gmgn", status="empty")), patch.object(
        fast_evidence, "_collect_x"
    ) as x, patch.object(fast_evidence, "_collect_fomo") as fomo:
        bundle = adapter.collect(chain="bsc", contract=ADDRESS, symbol="TEST", request_id="test")

    assert bundle["version"] == "2026-09-01"
    assert bundle["status"] == "success"
    assert bundle["evidence"][0]["source"] == "telegram"
    assert bundle["telegramContexts"] == telegram["contexts"]
    assert set(bundle["sourceDiagnostics"]) == {"telegram", "token_social", "gmgn_narrative"}
    x.assert_not_called()
    fomo.assert_not_called()


def test_missing_fomo_profile_requests_login_without_starting_browser(tmp_path):
    missing_profile = tmp_path / "missing-profile"
    with patch.object(fast_evidence, "_fomo_profile_dir", return_value=missing_profile):
        result = fast_evidence._collect_fomo("bsc", ADDRESS)

    assert result["evidence"] == []
    assert result["diagnostic"]["status"] == "login_required"
    assert result["diagnostic"]["code"] == "login_required"
    assert not missing_profile.exists()


def test_expired_fomo_collection_deadline_never_starts_a_browser(tmp_path):
    profile = tmp_path / "profile"
    profile.mkdir()
    with patch.object(fast_evidence, "_fomo_profile_dir", return_value=profile), patch.object(
        fast_evidence, "exclusive_browser"
    ) as browser_lock:
        result = fast_evidence._collect_fomo("bsc", ADDRESS, deadline=fast_evidence.time.monotonic() - 1)

    assert result["diagnostic"]["code"] == "collection_timeout"
    browser_lock.assert_not_called()


def test_fomo_does_not_launch_chromium_when_playwright_startup_uses_the_remaining_budget(tmp_path):
    profile = tmp_path / "profile"
    profile.mkdir()
    playwright = MagicMock()
    with patch.object(fast_evidence, "_fomo_profile_dir", return_value=profile), patch.object(
        fast_evidence, "_remaining_seconds", side_effect=(1.0, 1.0, 0.0)
    ), patch.object(fast_evidence, "exclusive_browser", return_value=nullcontext()), patch(
        "playwright.sync_api.sync_playwright", return_value=nullcontext(playwright)
    ):
        result = fast_evidence._collect_fomo("bsc", ADDRESS, deadline=1.0)

    assert result["diagnostic"]["code"] == "collection_timeout"
    playwright.chromium.launch_persistent_context.assert_not_called()


def test_fomo_uses_headful_chromium_by_default_for_the_privy_runtime(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    profile.mkdir()
    page = MagicMock()
    page.url = fast_evidence.FOMO_ENTRY_URL
    browser_context = MagicMock()
    browser_context.pages = [page]
    playwright = MagicMock()
    playwright.chromium.launch_persistent_context.return_value = browser_context
    monkeypatch.delenv("MEME_FOMO_HEADLESS", raising=False)

    with patch.object(fast_evidence, "_fomo_profile_dir", return_value=profile), patch.object(
        fast_evidence, "exclusive_browser", return_value=nullcontext()
    ), patch("playwright.sync_api.sync_playwright", return_value=nullcontext(playwright)), patch.object(
        fast_evidence,
        "_fomo_page_fetch",
        return_value={"nativeAvailable": True, "ok": False, "status": 401},
    ):
        result = fast_evidence._collect_fomo("bsc", ADDRESS)

    assert result["diagnostic"]["status"] == "login_required"
    assert playwright.chromium.launch_persistent_context.call_args.kwargs["headless"] is False
    browser_context.close.assert_called_once()


def test_fomo_nested_comment_uses_only_comment_text():
    assert fast_evidence._fomo_statement({"comment": {"comment": "Concrete thesis text"}}) == "Concrete thesis text"
    assert fast_evidence._fomo_statement({"comment": {"author": "private"}}) == ""


def test_local_adapter_never_exposes_source_exception_text():
    adapter = fast_evidence.LocalFastEvidenceAdapter()
    with patch.object(fast_evidence, "_collect_telegram", side_effect=RuntimeError("private-token-value")), patch.object(
        fast_evidence, "_collect_token_social", return_value=source_result("token_social", status="empty")
    ), patch.object(
        fast_evidence, "_collect_gmgn_narrative", return_value=source_result("gmgn", status="empty")
    ):
        bundle = adapter.collect(chain="bsc", contract=ADDRESS, symbol="TEST", request_id="test")

    assert bundle["status"] == "error"
    assert bundle["sourceDiagnostics"]["telegram"]["code"] == "collection_failed"
    assert bundle["sourceDiagnostics"]["telegram"]["errorType"] == "RuntimeError"
    assert "private-token-value" not in repr(bundle)


def test_gmgn_linked_page_does_not_request_fxtwitter():
    with patch.object(token_social, "_collect_account") as account, patch.object(
        token_social, "_collect_page", return_value=source_result("website", status="empty")
    ):
        result = token_social.collect({"twitter_username": "example", "website": "https://example.com"})
    account.assert_not_called()
    assert result["diagnostic"]["x_account"]["status"] == "disabled"


def test_page_parser_accepts_meta_without_name():
    parser = token_social._PageParser()
    parser.feed('<html><head><meta charset="utf-8"><title>Title</title></head><body><p>Text</p></body></html>')
    assert parser.title_parts == ["Title"]
    assert parser.paragraphs == [(False, "Text")]


def test_gmgn_narrative_is_collected_as_attributed_evidence():
    with patch.object(fast_evidence.gmgn_narrative, "collect", return_value={"narrative": "代币关联某个活动"}):
        result = fast_evidence._collect_gmgn_narrative("bsc", ADDRESS)
    assert result["evidence"][0]["source"] == "gmgn_narrative"
    assert result["evidence"][0]["metadata"]["source_name"] == "GMGN"


def test_cleanup_stale_browser_metrics_removes_only_expired_pma_files(tmp_path):
    profile = tmp_path / "profile"
    metrics_dir = profile / "BrowserMetrics"
    default_dir = profile / "Default"
    metrics_dir.mkdir(parents=True)
    default_dir.mkdir(parents=True)
    stale = metrics_dir / "BrowserMetrics-OLD.pma"
    fresh = metrics_dir / "BrowserMetrics-NEW.pma"
    other = metrics_dir / "keep.txt"
    cookies = default_dir / "Cookies"
    for path in (stale, fresh, other, cookies):
        path.write_bytes(b"data")

    now = 10_000.0
    os.utime(stale, (now - 3601.0, now - 3601.0))
    os.utime(fresh, (now - 600.0, now - 600.0))
    os.utime(other, (now - 7200.0, now - 7200.0))
    os.utime(cookies, (now - 7200.0, now - 7200.0))

    removed = fast_evidence._cleanup_stale_browser_metrics(profile, now=now)

    assert removed == 1
    assert not stale.exists()
    assert fresh.exists()
    assert other.exists()
    assert cookies.exists()


def test_fomo_cleans_stale_browser_metrics_around_chromium_session(tmp_path):
    profile = tmp_path / "profile"
    metrics_dir = profile / "BrowserMetrics"
    metrics_dir.mkdir(parents=True)
    stale = metrics_dir / "BrowserMetrics-STALE.pma"
    stale.write_bytes(b"x")
    old_ts = fast_evidence.time.time() - 7200.0
    os.utime(stale, (old_ts, old_ts))

    page = MagicMock()
    page.url = fast_evidence.FOMO_ENTRY_URL
    browser_context = MagicMock()
    browser_context.pages = [page]
    playwright = MagicMock()
    playwright.chromium.launch_persistent_context.return_value = browser_context

    with patch.object(fast_evidence, "_fomo_profile_dir", return_value=profile), patch.object(
        fast_evidence, "exclusive_browser", return_value=nullcontext()
    ), patch("playwright.sync_api.sync_playwright", return_value=nullcontext(playwright)), patch.object(
        fast_evidence,
        "_fomo_page_fetch",
        return_value={"nativeAvailable": True, "ok": False, "status": 401},
    ):
        result = fast_evidence._collect_fomo("bsc", ADDRESS)

    assert result["diagnostic"]["status"] == "login_required"
    assert not stale.exists()
    browser_context.close.assert_called_once()
