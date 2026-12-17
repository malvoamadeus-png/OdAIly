from __future__ import annotations

from datetime import UTC, datetime
from email.message import Message
from io import BytesIO
from urllib.error import HTTPError
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from packages.common.fxtwitter_fallback import XUserIdCache, XUserLookupResult
from packages.hottopic import capture


def test_with_replies_mode_skips_default_route_for_uncached_accounts(monkeypatch) -> None:
    from packages.common.fxtwitter_fallback import XUserIdCache

    monkeypatch.setenv("HOTTOPIC_FXTWITTER_TIMELINE_MODE", "with_replies")
    requests = []

    def fetch(url, params):
        requests.append((url, params))
        return {"code": 200, "results": []}

    monkeypatch.setattr(capture, "fetch_json", fetch)
    assert capture._fetch_profile_statuses_with_fallback(
        "PublicWriter", count=20, retries=0, before_request=None, include_reposts=True,
        user_id_cache=XUserIdCache(),
    ) == ([], [], None)
    assert requests == [("https://api.fxtwitter.com/2/profile/PublicWriter/statuses", {"count": 20, "with_replies": 1})]
from packages.hottopic.capture import AccountRow
from packages.hottopic.service import HotTopicService


def test_rate_limited_fxtwitter_response_is_structured_for_worker_backoff(monkeypatch) -> None:
    headers = Message()
    headers["Retry-After"] = "17"

    requests: list[str] = []

    def fail(*_args, **_kwargs):
        requests.append("request")
        raise HTTPError("https://api.fxtwitter.com/test", 429, "Too Many Requests", headers, BytesIO())

    monkeypatch.setattr(capture, "fetch_json", fail)
    items, latest, error = capture.scan_account(
        AccountRow("alice", "", "", 0, 0, False, "https://x.com/alice"),
        cutoff=datetime.now(UTC),
        timeline_count=10,
        retries=2,
    )

    assert items == []
    assert latest is None
    assert requests == ["request"]
    assert error == {
        "account": "alice",
        "kind": "rate_limited",
        "error": "HTTP Error 429: Too Many Requests",
        "http_status": 429,
        "retry_after_seconds": 17.0,
    }


def test_not_found_account_is_not_retried_immediately(monkeypatch) -> None:
    requests: list[str] = []
    headers = Message()

    def fail(*_args, **_kwargs):
        requests.append("request")
        raise HTTPError("https://api.fxtwitter.com/alice/statuses", 404, "Not Found", headers, BytesIO())

    monkeypatch.setattr(capture, "fetch_json", fail)
    monkeypatch.setattr(capture, "resolve_x_user", lambda _name: XUserLookupResult(status="not_found", reason="user_missing"))
    monkeypatch.setattr(capture.time, "sleep", lambda _seconds: pytest.fail("404 must not sleep and retry"))

    _items, _latest, error = capture.scan_account(
        AccountRow("alice", "", "", 0, 0, False, "https://x.com/alice"),
        cutoff=datetime.now(UTC),
        timeline_count=10,
        retries=1,
        user_id_cache=XUserIdCache(),
    )

    assert len(requests) == 1
    assert error is not None and error["kind"] == "not_found"
    assert error["http_status"] == 404
    assert not error.get("retryable")


def test_server_error_is_marked_for_scheduler_retry(monkeypatch) -> None:
    headers = Message()

    def fail(*_args, **_kwargs):
        raise HTTPError("https://api.fxtwitter.com/alice/statuses", 500, "Server Error", headers, BytesIO())

    monkeypatch.setattr(capture, "fetch_json", fail)
    monkeypatch.setattr(capture, "resolve_x_user", lambda _name: XUserLookupResult(status="unavailable", reason="test_stub"))

    _items, _latest, error = capture.scan_account(
        AccountRow("alice", "", "", 0, 0, False, "https://x.com/alice"),
        cutoff=datetime.now(UTC),
        timeline_count=10,
        retries=0,
        user_id_cache=XUserIdCache(),
    )

    assert error is not None and error["retryable"] is True


def test_one_account_retry_wait_does_not_block_another(monkeypatch) -> None:
    retry_wait_started = Event()
    release_retry = Event()
    first_account_calls = 0
    headers = Message()

    def fetch(url, _params=None):
        nonlocal first_account_calls
        if "/alice/" in url:
            first_account_calls += 1
            if first_account_calls == 1:
                raise HTTPError(url, 500, "Server Error", headers, BytesIO())
        return {"results": []}

    def sleep(_seconds: float) -> None:
        retry_wait_started.set()
        assert release_retry.wait(timeout=2)

    monkeypatch.setattr(capture, "fetch_json", fetch)
    monkeypatch.setattr(capture.time, "sleep", sleep)
    cutoff = datetime.now(UTC)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(
            capture.scan_account,
            AccountRow("alice", "", "", 0, 0, False, "https://x.com/alice"),
            cutoff=cutoff,
            timeline_count=10,
            retries=1,
        )
        assert retry_wait_started.wait(timeout=2)
        second = capture.scan_account(
            AccountRow("bob", "", "", 0, 0, False, "https://x.com/bob"),
            cutoff=cutoff,
            timeline_count=10,
            retries=1,
        )
        release_retry.set()
        first_result = first.result(timeout=2)

    assert second[2] is None
    assert first_result[2] is None
    assert first_account_calls == 2


def test_scan_account_recovers_fake_404_via_userid_and_with_replies(monkeypatch) -> None:
    calls: list[tuple[str, dict | None]] = []
    headers = Message()
    cache = XUserIdCache()
    now_str = datetime.now(UTC).strftime("%a %b %d %H:%M:%S +0000 %Y")

    def fake_fetch(url: str, params=None):
        calls.append((url, dict(params or {})))
        if "/2/profile/alice/statuses" in url:
            raise HTTPError(url, 404, "Not Found", headers, BytesIO())
        assert "/2/profile/id:777888/statuses" in url
        assert params and params.get("with_replies") == 1
        return {
            "results": [
                {
                    "id": "10",
                    "text": "Parent from stranger",
                    "created_at": now_str,
                    "author": {"id": "111", "screen_name": "stranger", "name": "Stranger"},
                },
                {
                    "id": "11",
                    "text": "Reply to stranger",
                    "created_at": now_str,
                    "author": {"id": "777888", "screen_name": "alice", "name": "Alice"},
                    "replying_to": {"screen_name": "stranger", "status": "10"},
                },
                {
                    "id": "12",
                    "text": "Alice original post",
                    "created_at": now_str,
                    "author": {"id": "777888", "screen_name": "alice", "name": "Alice"},
                },
                {
                    "id": "13",
                    "text": "Reposted alpha",
                    "created_at": now_str,
                    "author": {"id": "222", "screen_name": "bob", "name": "Bob"},
                    "reposted_by": {"screen_name": "alice"},
                },
            ]
        }

    monkeypatch.setattr(capture, "fetch_json", fake_fetch)

    items, _latest, error = capture.scan_account(
        AccountRow("alice", "", "", 0, 0, False, "https://x.com/alice"),
        cutoff=datetime.now(UTC).replace(year=2020),
        timeline_count=20,
        retries=0,
        include_investment_materials=True,
        user_id_cache=cache,
        user_resolver=lambda _name: XUserLookupResult(status="found", user_id="777888"),
    )

    assert error is None
    assert [item.tweet_id for item in items] == ["12", "13"]
    assert cache.get("alice") == "777888"
    assert len(calls) == 2


def test_scan_account_blocks_fake_404_when_fallback_fails_without_incrementing_not_found(monkeypatch) -> None:
    headers = Message()
    cache = XUserIdCache()

    def always_fail(url: str, params=None):
        code = 404 if "/2/profile/alice/statuses" in url else 500
        raise HTTPError(url, code, "Upstream error", headers, BytesIO())

    monkeypatch.setattr(capture, "fetch_json", always_fail)

    _items, _latest, error = capture.scan_account(
        AccountRow("alice", "", "", 0, 0, False, "https://x.com/alice"),
        cutoff=datetime.now(UTC),
        timeline_count=20,
        retries=0,
        user_id_cache=cache,
        user_resolver=lambda _name: XUserLookupResult(status="found", user_id="123429567"),
    )

    assert error is not None
    assert error["kind"] == "fetch_failed"
    assert error["http_status"] == 500
    assert HotTopicService._is_account_not_found(error) is False
    assert HotTopicService._is_rate_limited(error) is False


def test_scan_account_treats_unverified_404_as_fetch_failed_not_404(monkeypatch) -> None:
    headers = Message()

    def fail_404(url: str, params=None):
        raise HTTPError(url, 404, "Not Found", headers, BytesIO())

    monkeypatch.setattr(capture, "fetch_json", fail_404)

    _items, _latest, error = capture.scan_account(
        AccountRow("alice", "", "", 0, 0, False, "https://x.com/alice"),
        cutoff=datetime.now(UTC),
        timeline_count=20,
        retries=0,
        user_id_cache=XUserIdCache(),
        user_resolver=lambda _name: XUserLookupResult(status="unavailable", reason="rate_limited", rate_limited=True),
    )

    assert error is not None
    assert error["kind"] == "fetch_failed"
    assert error["http_status"] == 502
    assert HotTopicService._is_account_not_found(error) is False
    assert HotTopicService._is_rate_limited(error) is False


def test_identity_snapshot_recovers_via_with_replies_fallback(monkeypatch) -> None:
    headers = Message()
    now_str = datetime.now(UTC).strftime("%a %b %d %H:%M:%S +0000 %Y")

    def fake_fetch(url: str, params=None):
        if "/2/profile/alice/statuses" in url:
            raise HTTPError(url, 500, "Server Error", headers, BytesIO())
        return {
            "results": [
                {
                    "id": "201",
                    "text": "Official incident update.",
                    "created_at": now_str,
                    "author": {
                        "id": "555666",
                        "screen_name": "alice",
                        "name": "Alice Protocol",
                        "description": "Official account",
                    },
                }
            ]
        }

    monkeypatch.setattr(capture, "fetch_json", fake_fetch)

    snapshot = capture.fetch_account_identity_snapshot(
        "alice",
        retries=0,
        user_id_cache=XUserIdCache(),
        user_resolver=lambda _name: XUserLookupResult(status="found", user_id="555666"),
    )

    assert snapshot["status"] == "succeeded"
    assert snapshot["profile"]["display_name"] == "Alice Protocol"
    assert [p["tweet_id"] for p in snapshot["profile"]["posts"]] == ["201"]
