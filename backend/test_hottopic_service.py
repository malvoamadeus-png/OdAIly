from __future__ import annotations

import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from packages.hottopic.capture import AccountRow, ContentItem
from packages.hottopic.service import HotTopicService, open_worker_database


def item(handle: str, tweet_id: str, created_at: datetime) -> ContentItem:
    return ContentItem(
        account_screen_name=handle,
        account_name=handle,
        tweet_id=tweet_id,
        activity_type="original",
        author_screen_name=handle,
        author_name=handle,
        created_at=created_at.strftime("%a %b %d %H:%M:%S +0000 %Y"),
        created_at_iso=created_at.isoformat(),
        url=f"https://x.com/{handle}/status/{tweet_id}",
        text="A shared event update",
        expanded_text="A shared event update",
        quote_id=None,
        quote_author_screen_name=None,
        quote_text=None,
        reply_to=None,
        replies=0,
        reposts=0,
        quotes=0,
        likes=0,
        views=0,
    )


@pytest.fixture
def service(tmp_path: Path):
    value = HotTopicService(tmp_path / "hottopic.sqlite", workers=1)
    try:
        yield value
    finally:
        value.close()


def test_seed_defaults_every_account_to_hot_topic_enabled(service: HotTopicService) -> None:
    service.seed_accounts([
        {"screen_name": "hellojintao", "display_name": "hello"},
        {"screen_name": "TeamTrump", "display_name": "Trump"},
    ])
    accounts = {row["screen_name_lower"]: row for row in service.list_accounts()}
    assert accounts["hellojintao"]["status"] == "followed"
    assert accounts["hellojintao"]["hot_topic_enabled"] == 1
    assert accounts["teamtrump"]["status"] == "followed"
    assert accounts["teamtrump"]["hot_topic_enabled"] == 1


def test_due_account_queue_is_not_limited_by_worker_count(service: HotTopicService) -> None:
    service.seed_accounts([{"screen_name": f"account{index}"} for index in range(300)])

    due = service._due_accounts()

    assert len(due) == 300


def test_aggregate_advances_due_topic_lifecycle_without_new_inbox_rows(service: HotTopicService) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    service.aggregator.connection.execute(
        "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
        "seed_expires_at,matching_status,visibility) VALUES(?,?,?,?,?,?,?,?,?,?)",
        ("topic:expired-seed", "Old seed", "Old seed", "[]", "event", now.isoformat(), now.isoformat(),
         (now - timedelta(seconds=1)).isoformat(), "seed", "hidden"),
    )
    service.aggregator.connection.commit()

    result = service.aggregate()

    assert result is not None
    assert service.aggregator.connection.execute(
        "SELECT matching_status FROM topics WHERE topic_id='topic:expired-seed'"
    ).fetchone()[0] == "archived"
    assert result["metrics"]["lifecycle_refresh_count"] == 1


def test_due_account_poll_can_roll_through_bounded_batches(service: HotTopicService, monkeypatch) -> None:
    service.seed_accounts([{"screen_name": f"account{index}"} for index in range(300)])
    monkeypatch.setattr("packages.hottopic.service.scan_account", lambda account, **kwargs: ([], None, None))

    result = service.poll_due_accounts_once(limit=20)

    assert result == {"polled": 20, "accepted": 0, "errors": 0}
    assert len(service._due_accounts()) == 280


def test_retry_delay_does_not_hold_a_collector_worker(service: HotTopicService, monkeypatch) -> None:
    service.workers = 2
    service.seed_accounts([{"screen_name": name} for name in ("alpha", "beta", "gamma")])
    monkeypatch.setattr(service.collect_request_pacer, "wait", lambda: None)
    monkeypatch.setattr("packages.hottopic.service.COLLECT_RETRY_DELAY_SECONDS", 0.05)
    first_failure = threading.Event()
    other_accounts_done = threading.Event()
    attempts: dict[str, int] = {}
    completed: set[str] = set()
    completed_lock = threading.Lock()
    retry_waited_for_others: list[bool] = []

    def scan(account: AccountRow, **_kwargs):
        attempts[account.screen_name] = attempts.get(account.screen_name, 0) + 1
        if account.screen_name == "alpha" and attempts[account.screen_name] == 1:
            first_failure.set()
            return [], None, {"kind": "fetch_failed", "error": "HTTP 500", "retryable": True}
        if account.screen_name == "alpha":
            retry_waited_for_others.append(other_accounts_done.wait(timeout=2))
            return [], None, None

        assert first_failure.wait(timeout=2)
        with completed_lock:
            completed.add(account.screen_name)
            if completed == {"beta", "gamma"}:
                other_accounts_done.set()
        return [], None, None

    monkeypatch.setattr("packages.hottopic.service.scan_account", scan)

    result = service.poll_due_accounts_once(limit=3)

    assert result == {"polled": 3, "accepted": 0, "errors": 0}
    assert attempts == {"alpha": 2, "beta": 1, "gamma": 1}
    assert retry_waited_for_others == [True]


def test_due_account_poll_can_use_a_separate_collector_connection(service: HotTopicService, monkeypatch) -> None:
    from packages.hottopic.service import open_worker_database

    service.seed_accounts([{"screen_name": f"account{index}"} for index in range(3)])
    database = open_worker_database(service.path)
    monkeypatch.setattr("packages.hottopic.service.scan_account", lambda account, **kwargs: ([], None, None))
    try:
        result = service.poll_due_accounts_once(database)
    finally:
        database.close()

    assert result == {"polled": 3, "accepted": 0, "errors": 0}
    assert service.db.execute("SELECT COUNT(*) FROM hottopic_accounts WHERE last_polled_at IS NOT NULL").fetchone()[0] == 3


def test_hot_topic_read_models_expose_lifecycle_times(service: HotTopicService) -> None:
    first_generated = "2026-09-29T01:00:00+00:00"
    last_updated = "2026-09-29T03:00:00+00:00"
    with service.aggregator.connection:
        service.aggregator.connection.execute(
            "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
            "seed_expires_at,last_evidence_at,last_participation_at,matching_status,visibility,identity_revision,participant_count_1h,"
            "participant_count_6h,participant_count_24h,participant_velocity,hotness_score,retention_tier) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "topic:lifecycle", "Lifecycle topic", "Lifecycle topic", "[]", "event", first_generated, first_generated,
                "2026-09-30T01:00:00+00:00", last_updated, last_updated, "active", "visible", 1, 1, 2, 3, 1.0, 2.0, "permanent",
            ),
        )

    dashboard_topic = next(item for item in service.dashboard()["topics"] if item["id"] == "topic:lifecycle")
    detail = service.topic_detail("topic:lifecycle")

    assert dashboard_topic["firstGeneratedAt"] == first_generated
    assert dashboard_topic["lastUpdatedAt"] == last_updated
    assert detail is not None
    assert detail["firstGeneratedAt"] == first_generated
    assert detail["lastUpdatedAt"] == last_updated


def test_hot_topic_read_models_clean_existing_single_paragraph_brief(service: HotTopicService) -> None:
    first_generated = "2026-10-11T01:00:00+00:00"
    original = (
        "项目方公布PaperTrade交易机制，使用Hyperliquid报价作为参考，由自身LP充当交易对手方。"
        "项目方预计在网络升级后开放前端交易，并提醒用户提前存入资金。"
        "项目方还公布单个仓位上限及市场各方向的短时持仓容量，并说明管理员调整参数的权限。"
        "社区用户称两个钱包在Hyperliquid进行大额交易，同时在PaperTrade建立多头仓位。"
        "相关用户描述了利用外部价格波动平仓获利的路径，并要求项目方修复报价机制。"
        "另一则社区转述提供代币铸造与盈利支付队列的参数，但没有描述实际执行结果。"
        "上述上线安排、代币铸造和偿付规则属于项目方公布或社区转述的计划与参数，"
        "不应视为已全面上线后的实际结果。"
    )
    with service.db:
        service.db.execute(
            "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
            "seed_expires_at,last_evidence_at,matching_status,visibility,retention_tier) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            ("topic:papertrade", "PaperTrade", "PaperTrade", "[]", "event", first_generated, first_generated,
             first_generated, first_generated, "active", "visible", "permanent"),
        )
        service.db.execute(
            "INSERT INTO brief_revisions VALUES(?,?,?,?,?,?,?,?,?)",
            ("topic:papertrade", 1, "PaperTrade", original, "[]", "[]", first_generated, "became_visible", "hash"),
        )

    dashboard_brief = next(item["brief"] for item in service.dashboard()["topics"] if item["id"] == "topic:papertrade")
    detail = service.topic_detail("topic:papertrade")

    assert detail is not None
    assert detail["brief"] == dashboard_brief
    assert len(dashboard_brief.splitlines()) >= 2
    assert "不应视为已全面上线后的实际结果" not in dashboard_brief
    assert "社区用户称两个钱包" in dashboard_brief
    assert service.db.execute("SELECT brief FROM brief_revisions WHERE topic_id='topic:papertrade'").fetchone()[0] == original


def test_hidden_topic_is_not_exposed_by_detail_read_model(service: HotTopicService) -> None:
    with service.db:
        service.db.execute(
            "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
            "seed_expires_at,last_evidence_at,last_participation_at,matching_status,visibility,identity_revision,participant_count_1h,"
            "participant_count_6h,participant_count_24h,participant_velocity,hotness_score,retention_tier) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "topic:hidden-detail", "Hidden topic", "Hidden topic", "[]", "event", "2026-09-29T01:00:00+00:00",
                "2026-09-29T01:00:00+00:00", "2026-09-30T01:00:00+00:00", "2026-09-29T03:00:00+00:00",
                "2026-09-29T03:00:00+00:00", "active", "hidden", 1, 0, 0, 0, 0.0, 0.0, "transient",
            ),
        )

    assert service.topic_detail("topic:hidden-detail") is None


def test_legacy_status_endpoint_cannot_create_a_hidden_blacklist(service: HotTopicService) -> None:
    service.add_account("TeamTrump")
    with pytest.raises(ValueError, match="不支持"):
        service.set_account_status("TeamTrump", "blacklisted")
    account = service.list_x_agent_accounts()["items"][0]
    assert account["status"] == "followed"
    assert account["hotTopicEnabled"] is True


def test_watermark_rejects_history_and_content_counter_survives_cleanup(service: HotTopicService) -> None:
    service.add_account("alice")
    account = AccountRow("alice", "", "", 0, 0, False, "https://x.com/alice")
    watermark = datetime.fromisoformat(service.deployment_started_at())
    old = item("alice", "old", watermark - timedelta(seconds=1))
    fresh = item("alice", "fresh", watermark + timedelta(seconds=1))

    assert service._store_poll(account, [old], None, watermark.isoformat()) == 0
    assert service._store_poll(account, [fresh], None, watermark.isoformat()) == 1
    assert service.list_accounts()[0]["cumulative_content_count"] == 1

    with service.db:
        service.db.execute("UPDATE hottopic_inbox SET processed_at=?,collected_at=?", ((watermark - timedelta(hours=49)).isoformat(), (watermark - timedelta(hours=49)).isoformat()))
    service.maintain(force=True)
    assert service.list_accounts()[0]["cumulative_content_count"] == 1


def test_legacy_unfollow_maps_to_subscription_state(service: HotTopicService) -> None:
    service.add_account("alice")
    assert service.set_account_status("alice", "unfollowed")["status"] == "unfollowed"
    state = service.list_x_agent_accounts()["items"][0]
    assert state["hotTopicEnabled"] is False
    assert state["marketSentimentEnabled"] is False
    assert state["projectPromotionEnabled"] is False
    assert service.set_account_status("alice", "followed")["status"] == "followed"


def test_account_cleanup_job_preserves_permanent_evidence(service: HotTopicService) -> None:
    """Legacy cleanup rows remain bounded when an older database contains them."""
    service.add_account("alice")
    now = service.deployment_started_at()
    with service.aggregator.connection:
        service.aggregator.connection.executemany(
            "INSERT INTO content_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (f"content:{number}", f"tweet:{number}", "alice", "alice", "original", "text", "text", now,
                 f"https://x.com/alice/status/{number}", "{}", "{}", "{}", f"fingerprint:{number}")
                for number in range(3)
            ],
        )
        service.aggregator.connection.executemany(
            "INSERT INTO claims VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [
                (f"claim:{number}", f"content:{number}", "text", "statement", "[]", "", "", "", 1.0, 1.0, now)
                for number in range(3)
            ],
        )
        service.aggregator.connection.execute(
            "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
            "seed_expires_at,matching_status,visibility,identity_revision,participant_count_1h,participant_count_6h,"
            "participant_count_24h,participant_velocity,hotness_score,retention_tier) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("topic:permanent", "Shared event", "Shared event", "[]", "event", now, now, now,
             "active", "visible", 1, 1, 1, 1, 1.0, 1.0, "permanent"),
        )
        service.aggregator.connection.execute(
            "INSERT INTO memberships VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("membership:permanent", "claim:0", "topic:permanent", None, "primary", "new_fact", 1.0, "test", "test", now, None),
        )
        service.aggregator.connection.execute(
            "INSERT INTO topic_evidence(topic_id,claim_id) VALUES(?,?)", ("topic:permanent", "claim:1"),
        )

    with service.db:
        service.db.execute(
            "INSERT INTO hottopic_account_cleanup(screen_name_lower,queued_at,last_error) VALUES(?,?,NULL)",
            ("alice", now),
        )
    assert service.aggregator.connection.execute("SELECT COUNT(*) FROM content_items").fetchone()[0] == 3
    assert service.db.execute("SELECT COUNT(*) FROM hottopic_account_cleanup").fetchone()[0] == 1

    service.process_account_cleanup_jobs()

    assert {row[0] for row in service.aggregator.connection.execute("SELECT content_item_id FROM content_items")} == {"content:0", "content:1"}
    assert service.db.execute("SELECT COUNT(*) FROM hottopic_account_cleanup").fetchone()[0] == 0


def test_ai_brief_generation_does_not_hold_the_sqlite_write_lock(service: HotTopicService) -> None:
    """Network-bound brief generation must run after the aggregation commit."""
    now = service.deployment_started_at()
    writer_started = threading.Event()
    release_writer = threading.Event()
    errors: list[BaseException] = []

    def blocking_writer(*_args):
        writer_started.set()
        assert release_writer.wait(timeout=2)
        return {"title": "Shared event", "brief": "A confirmed shared event.", "source_claim_ids": ["claim:brief"]}

    service.aggregator.brief_writer = blocking_writer
    service.aggregator._refresh_all_topics = lambda _at, **_kwargs: {"transitions": {}, "affected_topic_ids": [], "refreshed_count": 0}  # type: ignore[method-assign]
    with service.aggregator.connection:
        service.aggregator.connection.execute(
            "INSERT INTO content_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("content:brief", "tweet:brief", "alice", "alice", "original", "Shared event announced", "Shared event announced", now,
             "https://x.com/alice/status/brief", "{}", "{}", "{}", "fingerprint:brief"),
        )
        service.aggregator.connection.execute(
            "INSERT INTO claims VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("claim:brief", "content:brief", "Shared event announced", "official_statement", "[]", "event", "", "", 1.0, 1.0, now),
        )
        service.aggregator.connection.execute(
            "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
            "seed_expires_at,matching_status,visibility,identity_revision,participant_count_1h,participant_count_6h,"
            "participant_count_24h,participant_velocity,hotness_score,retention_tier) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("topic:brief", "Shared event", "Shared event", "[]", "event", now, now, now,
             "active", "hidden", 1, 1, 1, 1, 1.0, 1.0, "permanent"),
        )
        service.aggregator.connection.execute(
            "INSERT INTO memberships VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("membership:brief", "claim:brief", "topic:brief", None, "primary", "new_fact", 1.0, "test", "test", now, None),
        )

    def aggregate() -> None:
        try:
            service.aggregator.process_batch([], now)
        except BaseException as exc:  # Surface worker failures in the test thread.
            errors.append(exc)

    worker = threading.Thread(target=aggregate)
    worker.start()
    assert writer_started.wait(timeout=1)
    blocker = open_worker_database(service.path)
    try:
        release_timer = threading.Timer(0.35, release_writer.set)
        release_timer.start()
        started = time.perf_counter()
        blocker.execute("BEGIN IMMEDIATE")
        elapsed = time.perf_counter() - started
        blocker.rollback()
        assert elapsed < 0.2
        release_timer.join()
    finally:
        release_writer.set()
        blocker.close()
    worker.join(timeout=2)
    assert not worker.is_alive()
    assert not errors


def test_aggregation_does_not_hold_the_account_directory_lock(service: HotTopicService) -> None:
    service.add_account("alice")
    account = AccountRow("alice", "", "", 0, 0, False, "https://x.com/alice")
    watermark = datetime.fromisoformat(service.deployment_started_at())
    service._store_poll(account, [item("alice", "slow-aggregate", watermark + timedelta(seconds=1))], None, watermark.isoformat())
    aggregation_started = threading.Event()
    release_aggregation = threading.Event()
    errors: list[BaseException] = []

    def slow_process(*_args, **_kwargs):
        aggregation_started.set()
        assert release_aggregation.wait(timeout=2)
        return {"metrics": {}}

    service.aggregator.process_batch = slow_process  # type: ignore[method-assign]

    def aggregate() -> None:
        try:
            service.aggregate()
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=aggregate)
    worker.start()
    assert aggregation_started.wait(timeout=1)
    started = time.perf_counter()
    service.set_x_agent_subscriptions(["alice"], {"market_sentiment_enabled": True})
    assert time.perf_counter() - started < 0.2
    release_aggregation.set()
    worker.join(timeout=2)
    assert not worker.is_alive()
    assert not errors


def test_permanent_topic_participation_updates_cumulative_metric(service: HotTopicService) -> None:
    service.add_account("alice")
    now = service.deployment_started_at()
    with service.db:
        service.db.execute(
            "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
            "seed_expires_at,matching_status,visibility,identity_revision,participant_count_1h,participant_count_6h,"
            "participant_count_24h,participant_velocity,hotness_score,retention_tier) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("topic:one", "Shared event", "Shared event", "[]", "event", now, now, now,
             "active", "visible", 1, 1, 1, 1, 1.0, 1.0, "permanent"),
        )
        service.db.execute(
            "INSERT INTO topic_participations(topic_id,activity_account,last_participation_at,last_content_item_id) VALUES(?,?,?,?)",
            ("topic:one", "Alice", now, "missing-content-is-not-referenced"),
        )
    service._refresh_hot_topic_counts()
    assert service.list_accounts()[0]["cumulative_hot_topic_count"] == 1


def test_retention_constants_are_applied(service: HotTopicService) -> None:
    started = datetime.fromisoformat(service.deployment_started_at())
    with service.db:
        service.db.execute("INSERT INTO hottopic_events(at,kind,detail_json) VALUES(?,?,?)", ((started - timedelta(days=6)).isoformat(), "old", "{}"))
    service.maintain(force=True)
    assert service.db.execute("SELECT COUNT(*) FROM hottopic_events WHERE kind='old'").fetchone()[0] == 0


def test_retention_cleanup_resumes_in_later_poll_cycles(service: HotTopicService) -> None:
    old = (datetime.now(UTC) - timedelta(days=4)).isoformat()
    with service.aggregator.connection:
        service.aggregator.connection.executemany(
            "INSERT INTO content_items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (f"content:{index}", f"tweet:{index}", "alice", "alice", "original", "text", "text", old,
                 f"https://example.com/{index}", "{}", "{}", "{}", f"fingerprint:{index}")
                for index in range(101)
            ],
        )

    first = service.maintain(force=True)
    assert first is not None
    assert first["deleted_content_items"] == 100
    assert first["retention_prune_pending"] == 1

    second = service.maintain()
    assert second is not None
    assert second["deleted_content_items"] == 1
    assert second["retention_prune_pending"] == 0
    assert service.aggregator.connection.execute("SELECT COUNT(*) FROM content_items").fetchone()[0] == 0


def test_rate_limit_backoff_only_changes_the_failing_account(service: HotTopicService, monkeypatch) -> None:
    service.seed_accounts([{"screen_name": "alice"}, {"screen_name": "bob"}])
    shared_cooldowns: list[float] = []
    monkeypatch.setattr(service.collect_request_pacer, "defer", shared_cooldowns.append, raising=False)
    before = service.db.execute(
        "SELECT next_due_at FROM hottopic_accounts WHERE screen_name_lower='bob'"
    ).fetchone()[0]
    rate_limited = {
        "kind": "rate_limited", "error": "HTTP Error 429", "retry_after_seconds": 900,
    }

    service._store_poll(
        AccountRow("alice", "", "", 0, 0, False, "https://x.com/alice"),
        [], rate_limited, datetime.now(UTC).isoformat(),
    )

    after = service.db.execute(
        "SELECT next_due_at FROM hottopic_accounts WHERE screen_name_lower='bob'"
    ).fetchone()[0]
    assert after == before
    assert shared_cooldowns == [900.0]


def test_collection_failures_back_off_per_account(service: HotTopicService) -> None:
    transient = {"kind": "fetch_failed", "error": "timed out"}
    rate_limited = {"kind": "rate_limited", "error": "HTTP Error 429", "retry_after_seconds": 900}

    assert service._next_poll_delay_seconds(transient, 1) == 600
    assert service._next_poll_delay_seconds(transient, 2) == 1200
    assert service._next_poll_delay_seconds(rate_limited, 1) == 900
    assert service._next_poll_delay_seconds(rate_limited, 2) == 1800


def test_maintain_records_sqlite_lock_and_leaves_the_worker_alive(service: HotTopicService) -> None:
    def locked(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    service.aggregator.reconcile_recent_topics = locked  # type: ignore[method-assign]

    assert service.maintain(force=True) is None
    event = service.db.execute(
        "SELECT kind,detail_json FROM hottopic_events WHERE kind='maintain_busy' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert event is not None
    assert "database is locked" in event["detail_json"]


def test_hottopic_service_can_defer_retrieval_cache_until_retrieval(tmp_path: Path) -> None:
    db_path = tmp_path / "lazy_hottopic.sqlite"
    seeded = HotTopicService(database_path=db_path, model="")
    seeded.aggregator.connection.execute(
        "INSERT INTO topics(topic_id,canonical_subject,core_entities_json,event_or_issue,working_title,matching_status,visibility,started_at,first_seen_at,seed_expires_at,last_evidence_at) "
        "VALUES('t-lazy','btc','[\"BTC\"]','btc rally','BTC Rally','active','visible','2026-11-24T00:00:00+00:00','2026-11-24T00:00:00+00:00','2026-11-25T00:00:00+00:00','2026-11-24T01:00:00+00:00')"
    )
    seeded.aggregator.connection.execute(
        "INSERT INTO retrieval_state(scope_type,scope_id,tokens_json,hard_keys_json,entities_json,representative_claim_ids_json,recent_claim_ids_json,updated_at) "
        "VALUES('topic','t-lazy','[\"btc\",\"rally\"]','[\"asset:btc\"]','[\"BTC\"]','[]','[]','2026-11-24T01:00:00+00:00')"
    )
    seeded.aggregator.connection.commit()
    seeded.close()

    reader = HotTopicService(database_path=db_path, model="", load_retrieval_cache=False)
    try:
        assert reader.aggregator._retrieval_cache_loaded is False
        assert reader.aggregator._retrieval_cache == {}
        assert reader.dashboard()["topics"]
        assert reader.aggregator._retrieval_cache_loaded is False
        reader.aggregator._ensure_retrieval_cache_loaded()
        assert reader.aggregator._retrieval_cache_loaded is True
        assert "t-lazy" in reader.aggregator._retrieval_cache
    finally:
        reader.close()


def test_store_poll_does_not_mark_suspected_invalid_on_intercepted_404(service: HotTopicService, monkeypatch) -> None:
    from email.message import Message
    from io import BytesIO
    from urllib.error import HTTPError
    from packages.common.fxtwitter_fallback import XUserIdCache, XUserLookupResult
    from packages.hottopic import capture

    service.seed_accounts([{"screen_name": "validacct"}, {"screen_name": "deletedacct"}])
    with service.db:
        service.db.execute("UPDATE hottopic_accounts SET consecutive_not_found=2 WHERE screen_name_lower='validacct'")

    headers = Message()
    monkeypatch.setattr(
        capture,
        "fetch_json",
        lambda url, _params=None: (_ for _ in ()).throw(HTTPError(url, 404, "Not Found", headers, BytesIO())),
    )
    monkeypatch.setattr(
        capture,
        "resolve_x_user",
        lambda name: (
            XUserLookupResult(status="found", user_id="12345")
            if name.lower() == "validacct"
            else XUserLookupResult(status="not_found", reason="user_missing")
        ),
    )
    monkeypatch.setattr(capture, "_get_user_id_cache", lambda: XUserIdCache())
    monkeypatch.setattr(service.collect_request_pacer, "wait", lambda: None)

    result = service.poll_due_accounts_once(limit=2)
    assert result["errors"] == 2

    rows = {
        row["screen_name_lower"]: row["consecutive_not_found"]
        for row in service.db.execute("SELECT screen_name_lower, consecutive_not_found FROM hottopic_accounts").fetchall()
    }
    assert rows["validacct"] == 0
    assert rows["deletedacct"] == 1
    x_agent_rows = {item["screenName"].lower(): item for item in service.list_x_agent_accounts()["items"]}
    assert x_agent_rows["validacct"]["consecutiveNotFoundCount"] == 0
    assert x_agent_rows["deletedacct"]["consecutiveNotFoundCount"] == 1
