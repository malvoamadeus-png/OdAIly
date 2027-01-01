from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from packages.hottopic.capture import item_to_content, reply_target
from packages.hottopic.service import HotTopicService
from packages.hottopic.x_list import (
    HotTopicXListManager,
    HotTopicXListSettings,
    HotTopicXListSlot,
    build_hottopic_x_list_manager_from_env,
)
from packages.x_capture.list_ssr import (
    XListCircuitBreaker,
    XListPollResult,
    XListSSRClient,
    load_x_list_member_handles_with_list_id,
    normalize_ssr_tweet_to_fxtwitter,
    parse_x_list_auth_slots,
)
from packages.x_capture.models import TweetCandidate


def _make_candidate(
    tweet_id: str,
    username: str,
    text: str,
    *,
    created_at: datetime,
    quote: dict[str, Any] | None = None,
    replying_to: dict[str, Any] | None = None,
) -> TweetCandidate:
    created_str = created_at.strftime("%a %b %d %H:%M:%S +0000 %Y")
    raw: dict[str, Any] = {
        "id": tweet_id,
        "url": f"https://x.com/{username}/status/{tweet_id}",
        "text": text,
        "created_at": created_str,
        "author": {"id": "12345", "screen_name": username, "name": username},
        "replies": 1,
        "reposts": 2,
        "retweets": 2,
        "quotes": 3,
        "likes": 4,
        "bookmarks": 5,
        "views": 100,
    }
    if quote is not None:
        raw["quote"] = quote
    if replying_to is not None:
        raw["replying_to"] = replying_to
    return TweetCandidate(
        tweet_id=tweet_id,
        author_username=username,
        author_display_name=username,
        text=text,
        created_at_raw=created_str,
        reply_count=1,
        retweet_count=2,
        like_count=4,
        bookmark_count=5,
        view_count=100,
        source="x_list_ssr",
        raw_payload=raw,
    )


class FakeListClient:
    def __init__(self, list_id: str, *, circuit: XListCircuitBreaker | None = None, slot_suffix: str = "") -> None:
        self.list_id = list_id
        self.list_url = f"https://x.com/i/lists/{list_id}"
        self.circuit = circuit or XListCircuitBreaker(transient_failure_threshold=2, transient_cooldown_seconds=300.0, auth_cooldown_seconds=1800.0)
        self.slot_suffix = slot_suffix
        self.calls = 0
        self.next_result: XListPollResult | None = None
        self.closed = False

    def reload_credentials_if_changed(self) -> bool:
        return False

    def fetch_list_timeline(self) -> XListPollResult:
        self.calls += 1
        assert self.next_result is not None
        return self.next_result

    def close(self) -> None:
        self.closed = True


def test_parse_x_list_auth_slots_numbered_and_unnumbered() -> None:
    numbered = {
        "X_LIST_ID_2": "222",
        "X_AUTH_TOKEN_2": "tok2",
        "X_CT0_2": "ct02",
        "X_LIST_ID_1": "111",
        "X_AUTH_TOKEN_1": "tok1",
        "X_CT0_1": "ct01",
    }
    slots = parse_x_list_auth_slots(numbered)
    assert [(s.slot, s.list_id, s.auth_token, s.ct0) for s in slots] == [
        ("1", "111", "tok1", "ct01"),
        ("2", "222", "tok2", "ct02"),
    ]

    single = {
        "X_LIST_ID": "999",
        "X_AUTH_TOKEN": "tok9",
        "X_CT0": "ct09",
    }
    slots_single = parse_x_list_auth_slots(single)
    assert [(s.slot, s.list_id) for s in slots_single] == [("1", "999")]

    incomplete = {
        "X_LIST_ID_1": "111",
        "X_AUTH_TOKEN_1": "tok1",
        "X_CT0_1": "ct01",
        "X_LIST_ID_2": "222",
        "X_AUTH_TOKEN_2": "tok2",
    }
    assert [s.slot for s in parse_x_list_auth_slots(incomplete)] == ["1"]


def test_list_ssr_client_slot_credential_reload_and_quotes_field(tmp_path: Path) -> None:
    env_file = tmp_path / "hottopic-x-list-auth.env"
    env_file.write_text(
        "X_LIST_ID_1=111\nX_AUTH_TOKEN_1=tok1\nX_CT0_1=ct01\n"
        "X_LIST_ID_2=222\nX_AUTH_TOKEN_2=tok2\nX_CT0_2=ct02\n",
        encoding="utf-8",
    )
    client2 = XListSSRClient(
        list_id="222",
        auth_token="tok2",
        ct0="ct02",
        auth_env_file=env_file,
        slot_suffix="_2",
    )
    client2.circuit.record_auth_failure("http_401")
    assert client2.circuit.is_open()

    future_mtime = os.path.getmtime(env_file) + 5.0
    env_file.write_text(
        "X_LIST_ID_1=111\nX_AUTH_TOKEN_1=tok1\nX_CT0_1=ct01\n"
        "X_LIST_ID_2=222\nX_AUTH_TOKEN_2=tok2-new\nX_CT0_2=ct02-new\n",
        encoding="utf-8",
    )
    os.utime(env_file, (future_mtime, future_mtime))
    assert client2.reload_credentials_if_changed() is True
    assert not client2.circuit.is_open()

    normalized = normalize_ssr_tweet_to_fxtwitter(
        {
            "rest_id": "999",
            "core": {"user_results": {"result": {"rest_id": "77", "core": {"screen_name": "alice", "name": "Alice"}}}},
            "details": {"full_text": "hello", "created_at_ms": 1735689600000},
            "counts": {"reply_count": 2, "retweet_count": 3, "quote_count": 7, "favorite_count": 11, "bookmark_count": 13},
            "views": {"count": "555"},
        }
    )
    assert normalized["quotes"] == 7
    assert normalized["replies"] == 2
    assert normalized["reposts"] == 3


def test_reply_target_handles_dict_shape() -> None:
    assert reply_target({"replying_to": {"status": "123456", "screen_name": "alice"}}) == "123456"
    assert reply_target({"replying_to": {"screen_name": "bob"}}) == "bob"
    assert reply_target({"replying_to": "charlie"}) == "charlie"
    assert reply_target({"replying_to": ["dave", "eve"]}) == "dave,eve"
    assert reply_target({"replying_to_status": {"id": "789"}}) == "789"
    assert reply_target({}) is None


def test_empty_or_missing_members_file_disables_slot_polling(tmp_path: Path) -> None:
    members_1 = tmp_path / "sync_state_1.json"
    members_2 = tmp_path / "sync_state_2.json"
    members_1.write_text(json.dumps({"list_id": "L1", "added": ["alice"]}), encoding="utf-8")
    # members_2 intentionally missing

    assert load_x_list_member_handles_with_list_id(members_1) == ("L1", {"alice"})
    assert load_x_list_member_handles_with_list_id(members_2) == (None, None)

    c1 = FakeListClient("L1")
    c2 = FakeListClient("L2")
    c1.next_result = XListPollResult(ok=True, attempt_url=c1.list_url, candidates_by_author={}, entries_count=10, total_candidates=0)
    c2.next_result = XListPollResult(ok=True, attempt_url=c2.list_url, candidates_by_author={}, entries_count=10, total_candidates=0)

    manager = HotTopicXListManager(
        slots=[HotTopicXListSlot(slot="1", client=c1), HotTopicXListSlot(slot="2", client=c2)],
        members_files=(members_1, members_2),
        poll_interval_seconds=30.0,
        poll_jitter_seconds=5.0,
    )
    stats = manager.poll_due_slots(
        active_accounts_loader=lambda: {},
        deployment_started_at=datetime.now(UTC) - timedelta(hours=1),
        persist_account_items=lambda _a, _i, _t: 0,
        touch_covered_accounts=lambda _h, _t: 0,
        release_to_fxtwitter=lambda _h, _t: 0,
        log_event=lambda _k, _d: None,
        force_all=True,
    )
    assert stats["slots_polled"] == 1
    assert c1.calls == 1
    assert c2.calls == 0
    assert manager.healthy_covered_accounts() == {"alice"}

    # Empty list JSON also stays inactive
    members_2.write_text(json.dumps({"list_id": "L2", "existing_members": [], "added": []}), encoding="utf-8")
    manager.reload_if_due(lambda: {}, force=True)
    assert manager.slots[1].is_active() is False
    assert manager.healthy_covered_accounts() == {"alice"}


def test_build_from_env_matches_auth_file_format(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / "hottopic-x-list-auth.env"
    env_file.write_text(
        "X_LIST_ID_1=2138897357358116967\nX_AUTH_TOKEN_1=tok1\nX_CT0_1=ct01\n\n"
        "X_LIST_ID_2=2138903589972291755\nX_AUTH_TOKEN_2=tok2\nX_CT0_2=ct02\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HOTTOPIC_X_LIST_ENABLED", "true")
    monkeypatch.setenv("HOTTOPIC_X_LIST_AUTH_ENV_FILE", str(env_file))
    manager = build_hottopic_x_list_manager_from_env()
    assert manager is not None
    assert [(s.slot, s.client.list_id, s.client.slot_suffix) for s in manager.slots] == [
        ("1", "2138897357358116967", "_1"),
        ("2", "2138903589972291755", "_2"),
    ]
    manager.close()


def test_multi_list_ingestion_touch_and_per_list_circuit_fallback(tmp_path: Path) -> None:
    db_path = tmp_path / "hottopic.sqlite"
    members_1 = tmp_path / "sync_state_1.json"
    members_2 = tmp_path / "sync_state_2.json"
    members_1.write_text(json.dumps({"list_id": "L1", "added": ["alice", "quiet_alice"]}), encoding="utf-8")
    members_2.write_text(json.dumps({"list_id": "L2", "added": ["bob"]}), encoding="utf-8")

    c1 = FakeListClient("L1")
    c2 = FakeListClient("L2")
    now_mono = [100.0]
    manager = HotTopicXListManager(
        slots=[
            HotTopicXListSlot(slot="1", client=c1, next_due_monotonic=100.0),
            HotTopicXListSlot(slot="2", client=c2, next_due_monotonic=100.0),
        ],
        members_files=(members_1, members_2),
        poll_interval_seconds=30.0,
        poll_jitter_seconds=5.0,
        account_touch_interval_seconds=300.0,
        monotonic=lambda: now_mono[0],
        rand_uniform=lambda _a, _b: 2.0,
    )

    service = HotTopicService(db_path, model="", workers=2, x_list_manager=manager)
    try:
        # Seed 4 accounts: alice & quiet_alice on L1, bob on L2, carol uncovered (sentiment-only)
        for handle in ("alice", "quiet_alice", "bob", "carol"):
            service.add_x_agent_account(handle)
        service.set_x_agent_subscriptions(["alice", "carol"], {"market_sentiment_enabled": True})
        service.set_x_agent_subscriptions(["carol"], {"hot_topic_enabled": False})

        post_time = datetime.now(UTC) + timedelta(seconds=1)
        c1.next_result = XListPollResult(
            ok=True,
            attempt_url=c1.list_url,
            entries_count=20,
            total_candidates=1,
            candidates_by_author={
                "alice": [
                    _make_candidate(
                        "1001",
                        "alice",
                        "BTC breakout reply",
                        created_at=post_time,
                        replying_to={"status": "1000", "screen_name": "alice"},
                    )
                ]
            },
        )
        c2.next_result = XListPollResult(
            ok=True,
            attempt_url=c2.list_url,
            entries_count=20,
            total_candidates=1,
            candidates_by_author={
                "bob": [
                    _make_candidate(
                        "2001",
                        "bob",
                        "ETH update",
                        created_at=post_time,
                        quote={"id": "1999", "text": "quoted context", "author": {"screen_name": "other"}},
                    )
                ]
            },
        )

        # Verify FXTwitter due queue excludes covered accounts and keeps uncovered carol
        covered = manager.healthy_covered_accounts()
        assert covered == {"alice", "quiet_alice", "bob"}
        due = service._due_accounts(exclude_accounts=covered)
        assert [row.screen_name.lower() for row in due] == ["carol"]

        stats = service.poll_x_lists_once(force_all=True)
        assert stats["slots_polled"] == 2
        assert stats["slots_ok"] == 2
        assert stats["accepted"] == 2

        inbox_rows = service.db.execute(
            "SELECT tweet_id, screen_name_lower, payload_json FROM hottopic_inbox ORDER BY tweet_id"
        ).fetchall()
        assert [(r["tweet_id"], r["screen_name_lower"]) for r in inbox_rows] == [
            ("1001", "alice"),
            ("2001", "bob"),
        ]
        alice_payload = json.loads(inbox_rows[0]["payload_json"])
        bob_payload = json.loads(inbox_rows[1]["payload_json"])
        assert alice_payload["reply_to"] == "1000"
        assert alice_payload["activity_type"] == "reply"
        assert bob_payload["activity_type"] == "quote"
        assert "引用 @other: quoted context" in bob_payload["expanded_text"]

        # Sentiment job queued for alice (market_sentiment_enabled=true)
        jobs = service.db.execute("SELECT tweet_id, module FROM x_agent_analysis_jobs").fetchall()
        assert [(j["tweet_id"], j["module"]) for j in jobs] == [("1001", "market_sentiment")]

        # Quiet account touched with future next_due_at
        quiet = service.db.execute(
            "SELECT next_due_at, last_success_at, consecutive_failures FROM hottopic_accounts WHERE screen_name_lower='quiet_alice'"
        ).fetchone()
        assert quiet["last_success_at"] is not None
        assert quiet["consecutive_failures"] == 0
        assert datetime.fromisoformat(quiet["next_due_at"]) > datetime.now(UTC)

        # Second poll with same tweets dedupes cleanly
        stats2 = service.poll_x_lists_once(force_all=True)
        assert stats2["accepted"] == 0
        assert stats2["new_tweets"] == 0

        # Simulate List 1 auth circuit open -> List 1 accounts released to FXTwitter, List 2 stays covered
        opened, wait_s = c1.circuit.record_auth_failure("http_401")
        c1.next_result = XListPollResult(
            ok=False,
            attempt_url=c1.list_url,
            status_code=401,
            error="X List auth/access blocked (http_401)",
            circuit_opened=opened,
            wait_seconds=wait_s,
        )
        # Re-open via poll_slot directly to verify release callback path
        c1.circuit.reset()
        c1.next_result = XListPollResult(
            ok=False,
            attempt_url=c1.list_url,
            status_code=401,
            error="X List auth/access blocked (http_401)",
            circuit_opened=True,
            wait_seconds=1800.0,
        )
        c1.circuit.record_auth_failure("http_401")
        stats3 = manager.poll_slot(
            manager.slots[0],
            deployment_started_at=datetime.fromisoformat(service.deployment_started_at()),
            persist_account_items=lambda a, items, at: service._persist_list_account_items(a, items, at),
            touch_covered_accounts=lambda handles, at: service._touch_list_covered_accounts(handles, now=at),
            release_to_fxtwitter=lambda handles, at: service._release_accounts_to_fxtwitter(handles, now=at),
            log_event=lambda k, d: service.event(k, d),
        )
        assert stats3["ok"] is False
        assert manager.healthy_covered_accounts() == {"bob"}

        due_after_open = [r.screen_name.lower() for r in service._due_accounts(exclude_accounts=manager.healthy_covered_accounts())]
        assert sorted(due_after_open) == ["alice", "carol", "quiet_alice"]

        # Verify health() exposes xList snapshot
        health = service.health()
        assert health["xList"]["enabled"] is True
        assert health["xList"]["healthyCoveredCount"] == 1
        assert health["xList"]["slots"][0]["circuitOpen"] is True
        assert health["xList"]["slots"][1]["circuitOpen"] is False
    finally:
        service.close()
