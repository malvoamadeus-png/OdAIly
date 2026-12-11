from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from packages.common.fxtwitter_fallback import (
    XAnonymousUserLookup,
    XUserIdCache,
    XUserLookupResult,
    filter_with_replies_results,
    parse_user_by_screen_name_payload,
)


def test_user_id_cache_persists_reloads_and_ignores_invalid_entries(tmp_path: Path) -> None:
    cache_path = tmp_path / "x_user_ids.json"
    cache = XUserIdCache(cache_path=cache_path, flush_interval_seconds=0.0)
    cache.remember("@VitalikButerin", "295218901")
    cache.remember("bad_id", "not-digits")
    assert cache.get("vitalikbuterin") == "295218901"
    assert cache.get("bad_id") is None

    reloaded = XUserIdCache(cache_path=cache_path)
    assert reloaded.get("VitalikButerin") == "295218901"

    assert reloaded.forget("vitalikbuterin") is True
    assert reloaded.get("VitalikButerin") is None
    reloaded2 = XUserIdCache(cache_path=cache_path)
    assert reloaded2.get("VitalikButerin") is None


def test_user_id_cache_learns_from_fxtwitter_results() -> None:
    cache = XUserIdCache()
    learned = cache.learn_from_fxtwitter_results(
        "EmberCN",
        [
            {"id": "1", "author": {"id": "999", "screen_name": "SomeoneElse"}},
            {"id": "2", "author": {"id": "1499656309565657089", "screen_name": "EmberCN"}},
        ],
    )
    assert learned == "1499656309565657089"
    assert cache.get("embercn") == "1499656309565657089"


def test_parse_user_by_screen_name_payload_classifies_found_missing_and_unavailable() -> None:
    found = parse_user_by_screen_name_payload(
        {"data": {"user": {"result": {"__typename": "User", "rest_id": "12", "core": {"screen_name": "jack"}}}}}
    )
    assert found == XUserLookupResult(status="found", user_id="12", screen_name="jack")

    missing = parse_user_by_screen_name_payload({"data": {"user": {}}})
    assert missing.status == "not_found"

    suspended = parse_user_by_screen_name_payload(
        {"data": {"user": {"result": {"__typename": "UserUnavailable", "reason": "Suspended"}}}}
    )
    assert suspended.status == "not_found"
    assert suspended.reason == "Suspended"

    errored = parse_user_by_screen_name_payload({"data": {"user": {}}, "errors": [{"message": "Rate limit"}]})
    assert errored.status == "unavailable"


def test_anonymous_user_lookup_activates_guest_token_and_retries_403() -> None:
    lookup = XAnonymousUserLookup(result_cache_ttl_seconds=0.0)
    session = MagicMock()

    guest_ok_1 = MagicMock(status_code=200)
    guest_ok_1.json.return_value = {"guest_token": "gt-1"}
    guest_ok_2 = MagicMock(status_code=200)
    guest_ok_2.json.return_value = {"guest_token": "gt-2"}
    session.post.side_effect = [guest_ok_1, guest_ok_2]

    gql_403 = MagicMock(status_code=403, headers={})
    gql_200 = MagicMock(status_code=200, headers={"x-rate-limit-remaining": "149"})
    gql_200.json.return_value = {
        "data": {"user": {"result": {"__typename": "User", "rest_id": "295218901", "core": {"screen_name": "VitalikButerin"}}}}
    }
    session.get.side_effect = [gql_403, gql_200]
    lookup._get_session = lambda: session  # type: ignore[method-assign]

    res = lookup.lookup("VitalikButerin")
    assert res == XUserLookupResult(status="found", user_id="295218901", screen_name="VitalikButerin")
    assert session.post.call_count == 2
    assert session.get.call_count == 2


def test_filter_with_replies_results_keeps_originals_self_threads_and_optional_reposts() -> None:
    raw = [
        {"id": "1", "author": {"screen_name": "alice"}, "replying_to": None},
        {"id": "2", "author": {"screen_name": "alice"}, "replying_to": {"screen_name": "alice", "status": "1"}},
        {"id": "3", "author": {"screen_name": "bob"}, "replying_to": None},
        {"id": "4", "author": {"screen_name": "alice"}, "replying_to": {"screen_name": "bob", "status": "3"}},
        {"id": "5", "author": {"screen_name": "carol"}, "reposted_by": {"screen_name": "alice"}},
    ]

    without_reposts = filter_with_replies_results(raw, screen_name="alice", include_reposts=False)
    assert [item["id"] for item in without_reposts] == ["1", "2"]

    with_reposts = filter_with_replies_results(raw, screen_name="alice", include_reposts=True)
    assert [item["id"] for item in with_reposts] == ["1", "2", "5"]
