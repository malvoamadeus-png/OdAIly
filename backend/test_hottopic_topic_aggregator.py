from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from packages.hottopic.topic_aggregator import ContentItem, EventIdentity, ModelBriefWriter, TopicAggregator, TopicAssessment, TopicClaimReviewer, TopicEventMergeReviewer, dt, format_hot_topic_threshold_message, stable_id


def test_datetime_helper_accepts_postgres_datetime() -> None:
    value = datetime(2026, 11, 19, 4, 0, tzinfo=UTC)
    assert dt(value) == value


def test_hot_topic_threshold_alert_is_once_per_merged_identity_and_claimable(tmp_path: Path) -> None:
    from packages.common.time_utils import SHANGHAI_TZ

    aggregator = TopicAggregator(tmp_path / "threshold.sqlite")
    now_dt = datetime.now(UTC)
    now = now_dt.isoformat()
    later_seed = (now_dt - timedelta(minutes=10)).isoformat()
    unrelated_earlier = (now_dt - timedelta(hours=4)).isoformat()
    first_support_dt = now_dt - timedelta(minutes=45)
    first_support = first_support_dt.isoformat()
    expected_origin = first_support_dt.astimezone(SHANGHAI_TZ)
    session_id = "a" * 32
    try:
        with aggregator.connection:
            for topic_id, title in (("topic:source", "Merged source title"), ("topic:target", "Final target title")):
                aggregator.connection.execute(
                    "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
                    "seed_expires_at,matching_status,visibility) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (topic_id,title,title,"[]","event",later_seed,later_seed,now,"active","visible"),
                )
            for item_id, tweet_id, account, created_at, claim_id, decision in (
                ("item:unrelated", "101", "noise", unrelated_earlier, "claim:unrelated", "unrelated"),
                ("item:support", "102", "first_speaker", first_support, "claim:support", "support"),
            ):
                aggregator.connection.execute(
                    "INSERT INTO content_items(content_item_id,tweet_id,activity_account,author,activity_type,content_text,expanded_text,created_at,source_url,metrics_json,references_json,raw_payload_json,fingerprint) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (item_id, tweet_id, account, account, "original", "text", "text", created_at, "https://x.com/i", "{}", "{}", "{}", item_id),
                )
                aggregator.connection.execute(
                    "INSERT INTO claims(claim_id,content_item_id,claim_text,claim_kind,entities_json,action_or_issue,stance,evidence_span,confidence,information_value,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (claim_id, item_id, "text", "reported_fact", "[]", "event", "neutral", "text", 0.8, 0.8, created_at),
                )
                aggregator.connection.execute(
                    "INSERT INTO memberships(membership_id,claim_id,topic_id,thread_id,topic_role,role,match_score,decision_source,decision_reason,created_at) "
                    "VALUES(?,?,?,NULL,'primary','new_fact',0.9,'test','test',?)",
                    ("mem:" + claim_id, claim_id, "topic:source", created_at),
                )
                aggregator.connection.execute(
                    "INSERT INTO topic_claim_reviews(claim_id,topic_id,decision,confidence,reason,model,reasoning_effort,input_hash,reviewed_at) "
                    "VALUES(?,?,?,0.9,'test','m','none','h',?)",
                    (claim_id, "topic:source", decision, now),
                )
            aggregator.connection.execute(
                "INSERT INTO topic_merges(merge_id,source_topic_id,target_topic_id,reason,created_at) VALUES(?,?,?,?,?)",
                ("merge:1","topic:source","topic:target","same event",now),
            )

        assert aggregator.wechat_threshold_poll({"session_id": session_id, "ready": False}) == {"items": []}
        alert_at = datetime.now(UTC).isoformat()
        assert aggregator._enqueue_hot_topic_threshold_alert("topic:source",6,alert_at)
        assert not aggregator._enqueue_hot_topic_threshold_alert("topic:target",15,alert_at)
        result = aggregator.wechat_threshold_poll({"session_id": session_id, "ready": True})
        assert len(result["items"]) == 1
        assert result["items"][0]["message"] == (
            "X突然热点：Merged source title\n"
            "讨论人数：6\n"
            f"源头时间：{expected_origin.month}月{expected_origin.day}日 {expected_origin.hour:02d}:{expected_origin.minute:02d}"
        )
        assert aggregator.wechat_threshold_ack({
            "id": result["items"][0]["id"], "session_id": session_id, "ok": True,
        }) == {"acknowledged": True}
        assert aggregator.wechat_threshold_poll({"session_id": session_id, "ready": True}) == {"items": []}
    finally:
        aggregator.close()


def test_hot_topic_threshold_alert_skips_when_source_older_than_two_hours(tmp_path: Path) -> None:
    aggregator = TopicAggregator(tmp_path / "threshold-age.sqlite")
    now_dt = datetime.now(UTC)
    now = now_dt.isoformat()
    stale_origin = (now_dt - timedelta(hours=2, minutes=1)).isoformat()
    boundary_origin = (now_dt - timedelta(hours=2)).isoformat()
    session_id = "c" * 32
    try:
        with aggregator.connection:
            for topic_id, title, origin in (
                ("topic:stale", "Stale topic", stale_origin),
                ("topic:boundary", "Boundary topic", boundary_origin),
                ("topic:expired_pending", "Expired pending topic", stale_origin),
            ):
                aggregator.connection.execute(
                    "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
                    "seed_expires_at,matching_status,visibility) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (topic_id, title, title, "[]", "event", origin, origin, now, "active", "visible"),
                )

        assert aggregator.wechat_threshold_poll({"session_id": session_id, "ready": False}) == {"items": []}
        assert not aggregator._enqueue_hot_topic_threshold_alert("topic:stale", 6, now)
        assert aggregator._enqueue_hot_topic_threshold_alert("topic:boundary", 6, now)

        # Even if a pending row already existed with an expired source_started_at, poll skips it.
        with aggregator.connection:
            aggregator.connection.execute(
                "INSERT INTO hottopic_threshold_alerts(alert_id,topic_id,title,participant_count,source_started_at,created_at) "
                "VALUES(?,?,?,?,?,?)",
                ("alert:stale-pending", "topic:expired_pending", "Expired pending topic", 6, stale_origin, datetime.now(UTC).isoformat()),
            )
            aggregator.connection.execute(
                "UPDATE hottopic_threshold_alerts SET source_started_at=? WHERE topic_id='topic:boundary'",
                (stale_origin,),
            )
        assert aggregator.wechat_threshold_poll({"session_id": session_id, "ready": True}) == {"items": []}
    finally:
        aggregator.close()


def test_format_hot_topic_threshold_message_uses_shanghai_time() -> None:
    assert format_hot_topic_threshold_message(
        title="$HYPE 遭遇抛压",
        participant_count=6,
        source_started_at="2026-12-29T23:05:00+00:00",
    ) == (
        "X突然热点：$HYPE 遭遇抛压\n"
        "讨论人数：6\n"
        "源头时间：12月30日 07:05"
    )


def test_hot_topic_threshold_alert_fires_on_first_visible_24h_crossing_only(tmp_path: Path, monkeypatch) -> None:
    aggregator = TopicAggregator(tmp_path / "threshold-crossing.sqlite")
    now = datetime.now(UTC)
    topic_id = "topic:threshold"
    accounts = {f"account:{index}" for index in range(6)}
    monkeypatch.setattr(
        aggregator,"_assess_topic",
        lambda _topic_id, _current: TopicAssessment(frozenset(accounts),1.0,"test",True),
    )
    try:
        with aggregator.connection:
            aggregator.connection.execute(
                "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
                "seed_expires_at,last_participation_at,matching_status,visibility,participant_count_24h) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (topic_id,"Threshold title","Threshold title","[]","event",now.isoformat(),now.isoformat(),
                 (now+timedelta(days=1)).isoformat(),now.isoformat(),"active","visible",5),
            )
            for account in sorted(accounts)[:5]:
                aggregator.connection.execute(
                    "INSERT INTO topic_participations(topic_id,activity_account,last_participation_at,last_content_item_id) VALUES(?,?,?,?)",
                    (topic_id,account,now.isoformat(),"item:"+account),
                )
        aggregator._refresh_all_topics(now.isoformat(),topic_ids={topic_id})
        assert aggregator.connection.execute("SELECT COUNT(*) FROM hottopic_threshold_alerts").fetchone()[0] == 0
        with aggregator.connection:
            account = sorted(accounts)[5]
            aggregator.connection.execute(
                "INSERT INTO topic_participations(topic_id,activity_account,last_participation_at,last_content_item_id) VALUES(?,?,?,?)",
                (topic_id,account,now.isoformat(),"item:"+account),
            )
        aggregator._refresh_all_topics(now.isoformat(),topic_ids={topic_id})
        assert aggregator.connection.execute("SELECT COUNT(*) FROM hottopic_threshold_alerts").fetchone()[0] == 1
        aggregator._refresh_all_topics(now.isoformat(),topic_ids={topic_id})
        assert aggregator.connection.execute("SELECT COUNT(*) FROM hottopic_threshold_alerts").fetchone()[0] == 1
    finally:
        aggregator.close()


def test_postgres_threshold_alert_sql_uses_single_recursive_union() -> None:
    from packages.hottopic.postgres_repository import HotTopicAggregationUnitOfWork

    captured: list[tuple[str, tuple[object, ...] | None]] = []

    class FakeResult:
        def __init__(self, rows: list[dict[str, object]]) -> None:
            self._rows = rows

        def fetchall(self) -> list[dict[str, object]]:
            return list(self._rows)

        def fetchone(self) -> dict[str, object] | None:
            return self._rows[0] if self._rows else None

    now_at = datetime(2026, 12, 29, 10, 30, tzinfo=UTC)
    fresh_origin = datetime(2026, 12, 29, 9, 54, tzinfo=UTC)
    stale_origin = datetime(2026, 12, 29, 8, 29, tzinfo=UTC)

    class FakeConnection:
        def __init__(self, origin: datetime) -> None:
            self.origin = origin

        def execute(self, sql: str, params=None):
            captured.append((sql, params))
            if "WITH RECURSIVE lineage" in sql:
                return FakeResult([{"topic_id": "topic:a"}, {"topic_id": "topic:b"}])
            if "FROM hottopic_threshold_alerts" in sql:
                return FakeResult([])
            if "FROM topics t" in sql:
                return FakeResult([{"working_title": "Working", "title": "Brief Title", "source_started_at": self.origin}])
            return FakeResult([])

    uow = HotTopicAggregationUnitOfWork(FakeConnection(fresh_origin))
    assert uow.enqueue_hot_topic_threshold_alert(topic_id="topic:a", participant_count=6, at=now_at)
    cte_sql = next(sql for sql, _ in captured if "WITH RECURSIVE lineage" in sql)
    assert cte_sql.upper().count(" UNION ") == 1
    assert "CASE WHEN m.source_topic_id=l.topic_id THEN m.target_topic_id ELSE m.source_topic_id END" in cte_sql
    insert_sql, insert_params = next((sql, params) for sql, params in captured if "INSERT INTO hottopic_threshold_alerts" in sql)
    assert "source_started_at" in insert_sql
    assert insert_params is not None and insert_params[4] == fresh_origin

    captured.clear()
    stale_uow = HotTopicAggregationUnitOfWork(FakeConnection(stale_origin))
    assert not stale_uow.enqueue_hot_topic_threshold_alert(topic_id="topic:a", participant_count=6, at=now_at)
    assert not any("INSERT INTO hottopic_threshold_alerts" in sql for sql, _ in captured)


def test_postgres_batch_rollback_reloads_retrieval_cache_unit(tmp_path: Path, monkeypatch) -> None:
    from contextlib import contextmanager

    class FakeUnit:
        def batch_result(self, batch_id: str):
            return None

        def count_topics_by_status(self, status: str) -> int:
            return 0

        def content_exists(self, tweet_id: str) -> bool:
            return False

        def insert_content_item(self, *, item, fingerprint: str) -> bool:
            return True

        def insert_claim(self, *, claim, created_at: str) -> None:
            return None

        def create_seed(self, *, topic_id: str, claim, item) -> None:
            return None

        def attach_claim(self, **_kwargs) -> None:
            return None

        def retrieval_source_rows(self, topic_id: str):
            return [], {"topic_id": topic_id, "matching_status": "seed", "event_or_issue": "launch",
                        "last_evidence_at": datetime.now(UTC), "started_at": datetime.now(UTC)}

        def save_retrieval_state(self, **_kwargs) -> None:
            return None

    class FakeRepo:
        def __init__(self) -> None:
            self.load_calls = 0

        def load_topic_retrieval_cache(self):
            self.load_calls += 1
            return []

        @contextmanager
        def aggregation_transaction(self):
            yield FakeUnit()

    repo = FakeRepo()
    aggregator = TopicAggregator(tmp_path / "unused.sqlite", postgres_repository=repo)
    now = datetime.now(UTC)
    item = ContentItem(
        content_item_id="tweet:1", tweet_id="1", activity_account="alice", author="alice",
        activity_type="original", content_text="$ACME launched mainnet today.",
        expanded_text="$ACME launched mainnet today.", created_at=now.isoformat(),
        source_url="https://x.com/alice/status/1", metrics={}, references={}, raw_payload={},
    )
    monkeypatch.setattr(aggregator, "_refresh_all_topics", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")))
    try:
        try:
            aggregator._process_batch_postgres([item], now.isoformat(), "batch:1", 0.0)
            raise AssertionError("expected RuntimeError")
        except RuntimeError as exc:
            assert str(exc) == "boom"
        assert repo.load_calls == 2
        assert aggregator._retrieval_cache == {}
    finally:
        aggregator.close()


def profile(
    started_at: datetime,
    *,
    entities: set[str],
    event_kinds: set[str],
    participants: set[str],
    primary_assets: set[str] | None = None,
    identity: EventIdentity | None = None,
) -> dict[str, object]:
    return {
        "topic": {"started_at": started_at.astimezone(UTC).isoformat()},
        "identity": identity or EventIdentity(frozenset(), frozenset(entities), frozenset(entities), frozenset(), frozenset(entities)),
        "event_kinds": event_kinds,
        "participants": participants,
        "primary_assets": primary_assets or set(),
        "primary_contracts": set(),
        "asset_accounts": {},
        "launch_accounts": participants if "launch" in event_kinds else set(),
    }


def test_non_asset_event_identity_merges_across_independent_accounts() -> None:
    now = datetime.now(UTC)
    launch = profile(
        now,
        entities={"binance", "pancakeswap", "binancewallet"},
        event_kinds={"launch"},
        participants={"official", "commentator", "researcher"},
    )
    follow_up = profile(
        now + timedelta(minutes=20),
        entities={"binance", "pancakeswap", "polymarket", "binancewallet"},
        event_kinds={"launch"},
        participants={"analyst", "trader"},
        primary_assets={"ppoly"},
    )

    assert TopicAggregator._topics_share_continuous_subject(launch, follow_up) == (
        True,
        "shared named event identity=['binance', 'binancewallet', 'pancakeswap']; kind=launch",
    )


def test_topic_pair_review_merges_stages_but_separates_other_incident(tmp_path: Path) -> None:
    now = datetime(2026, 9, 30, tzinfo=UTC)

    def reviewer(cases):
        rows = []
        for case in cases:
            texts = " ".join(item["text"] for side in ("left", "right") for item in case[side]["evidence"])
            same = "investigation" in texts and "withdrawals" in texts and "security" not in texts
            rows.append({
                "case_id": case["case_id"], "decision": "merge" if same else "separate",
                "confidence": 0.95, "reason": "同一资金事件的后续处置" if same else "不同事件",
                "shared_event_fact": "Bitget withdrawal incident" if same else "",
                "evidence_claim_ids": [case["left"]["evidence"][0]["claim_id"], case["right"]["evidence"][0]["claim_id"]],
                "model": "gpt-6-luna", "reasoning_effort": "high",
            })
        return rows

    aggregator = TopicAggregator(tmp_path / "topics.sqlite", topic_merge_reviewer=reviewer)
    try:
        examples = [
            ("topic:withdrawals", "Bitget paused withdrawals after a hot wallet incident", "withdrawals"),
            ("topic:investigation", "Bitget published investigation progress on the hot wallet incident", "investigation"),
            ("topic:security", "Bitget launched a separate security product", "security"),
        ]
        with aggregator.connection:
            for index, (topic_id, title, _kind) in enumerate(examples):
                at = (now + timedelta(minutes=index)).isoformat()
                aggregator.connection.execute(
                    "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
                    "seed_expires_at,last_evidence_at,matching_status,visibility) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (topic_id, title, "Bitget", '["Bitget"]', "event", at, at, (now + timedelta(days=1)).isoformat(), at, "seed", "visible"),
                )
                for actor in range(2):
                    item_id, claim_id = f"content:{index}:{actor}", f"claim:{index}:{actor}"
                    account = f"account:{index}:{actor}"
                    aggregator.connection.execute(
                        "INSERT INTO content_items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (item_id, item_id, account, account, "original", title, title, at, "https://x.com/example", "{}", "{}", "{}", item_id),
                    )
                    aggregator.connection.execute(
                        "INSERT INTO claims VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (claim_id, item_id, title, "reported_fact", '["Bitget"]', "event", "", "", 1.0, 1.0, at),
                    )
                    aggregator.connection.execute(
                        "INSERT INTO memberships VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (f"membership:{index}:{actor}", claim_id, topic_id, None, "primary", "new_fact", 1.0, "test", "test", at, None),
                    )
                    aggregator.connection.execute("INSERT INTO topic_participations VALUES(?,?,?,?)", (topic_id, account, at, item_id))
                aggregator._update_retrieval(topic_id, at)
        result = aggregator.reconcile_recent_topics(now + timedelta(hours=1))
        assert len(result["topic_merges"]) == 1
        assert {row["decision"] for row in aggregator.connection.execute("SELECT decision FROM topic_pair_reviews")} == {"merge", "separate"}
        assert aggregator.connection.execute("SELECT COUNT(*) FROM topics WHERE matching_status='archived'").fetchone()[0] == 1
        assert aggregator.reconcile_recent_topics(now + timedelta(hours=1))["topic_merges"] == []
    finally:
        aggregator.close()


def test_topic_pair_review_excludes_hidden_topics(tmp_path: Path) -> None:
    reviewed_cases = []

    def reviewer(cases):
        reviewed_cases.extend(cases)
        return []

    aggregator = TopicAggregator(tmp_path / "topics.sqlite", topic_merge_reviewer=reviewer)
    now = datetime(2026, 9, 30, tzinfo=UTC)
    try:
        with aggregator.connection:
            for index, (topic_id, visibility) in enumerate((("topic:visible", "visible"), ("topic:hidden", "hidden"))):
                at = (now + timedelta(minutes=index)).isoformat()
                aggregator.connection.execute(
                    "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
                    "seed_expires_at,last_evidence_at,last_participation_at,matching_status,visibility,identity_revision,participant_count_1h,"
                    "participant_count_6h,participant_count_24h,participant_velocity,hotness_score,retention_tier) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (topic_id, "Justin Drake fortress mode", "Justin Drake fortress mode", '["Justin Drake", "fortress"]', "event", at, at,
                     (now + timedelta(days=1)).isoformat(), at, at, "seed", visibility, 1, 0, 0, 0, 0.0, 0.0, "transient"),
                )
                item_id, claim_id = f"content:{index}", f"claim:{index}"
                account = f"account:{index}"
                text = "Justin Drake called for fortress mode preparation"
                aggregator.connection.execute(
                    "INSERT INTO content_items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (item_id, item_id, account, account, "original", text, text, at, "https://x.com/example", "{}", "{}", "{}", item_id),
                )
                aggregator.connection.execute(
                    "INSERT INTO claims VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (claim_id, item_id, text, "reported_fact", '["Justin Drake", "fortress"]', "event", "", "", 1.0, 1.0, at),
                )
                aggregator.connection.execute(
                    "INSERT INTO memberships VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (f"membership:{index}", claim_id, topic_id, None, "primary", "new_fact", 1.0, "test", "test", at, None),
                )
                aggregator.connection.execute("INSERT INTO topic_participations VALUES(?,?,?,?)", (topic_id, account, at, item_id))
                aggregator._update_retrieval(topic_id, at)
        aggregator._reload_retrieval_cache()

        result = aggregator._review_topic_pairs({"topic:visible", "topic:hidden"}, now.isoformat())

        assert result == []
        assert reviewed_cases == []
        assert aggregator.connection.execute("SELECT COUNT(*) FROM topic_pair_reviews").fetchone()[0] == 0
    finally:
        aggregator.close()


def test_topic_merge_reviewer_uses_luna_with_high_reasoning() -> None:
    reviewer = TopicEventMergeReviewer(base_url="https://example.test/v1", api_key="test", max_attempts=1)
    requests = []

    def post(request):
        payload = json.loads(request.data.decode("utf-8"))
        requests.append(payload)
        return {"choices": [{"message": {"content": json.dumps({"reviews": [
            {"case_id": "pair:1", "decision": "separate", "confidence": 0.9, "reason": "different event"}
        ]})}}]}

    reviewer._post_json = post  # type: ignore[method-assign]
    result = reviewer([{"case_id": "pair:1", "left": {"evidence": []}, "right": {"evidence": []}}])
    assert result[0]["model"] == "gpt-6-luna"
    assert [request["model"] for request in requests] == ["gpt-6-luna"]
    assert all(request["reasoning_effort"] == "high" for request in requests)


def test_transient_pruning_removes_topic_pair_reviews_before_topics(tmp_path: Path) -> None:
    aggregator = TopicAggregator(tmp_path / "topics.sqlite")
    old = datetime(2026, 9, 25, tzinfo=UTC)
    try:
        with aggregator.connection:
            for topic_id in ("topic:old-a", "topic:old-b"):
                aggregator.connection.execute(
                    "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
                    "seed_expires_at,last_evidence_at,matching_status,visibility) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (topic_id, topic_id, topic_id, "[]", "event", old.isoformat(), old.isoformat(),
                     (old + timedelta(days=1)).isoformat(), old.isoformat(), "archived", "hidden"),
                )
            aggregator.connection.execute(
                "INSERT INTO topic_pair_reviews(left_topic_id,right_topic_id,input_hash,decision,reason,reviewed_at) VALUES(?,?,?,?,?,?)",
                ("topic:old-a", "topic:old-b", "hash", "separate", "different", old.isoformat()),
            )
        aggregator.prune_transient_state(old + timedelta(days=4))
        assert aggregator.connection.execute("SELECT COUNT(*) FROM topic_pair_reviews").fetchone()[0] == 0
        assert aggregator.connection.execute("SELECT COUNT(*) FROM topics").fetchone()[0] == 0
    finally:
        aggregator.close()


def test_transient_pruning_is_bounded_and_reports_remaining_work(tmp_path: Path) -> None:
    aggregator = TopicAggregator(tmp_path / "topics.sqlite")
    old = datetime(2026, 9, 25, tzinfo=UTC).isoformat()
    try:
        with aggregator.connection:
            for index in range(3):
                aggregator.connection.execute(
                    "INSERT INTO content_items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (f"content:{index}", f"tweet:{index}", "alice", "alice", "original", "text", "text", old,
                     f"https://example.com/{index}", "{}", "{}", "{}", f"fingerprint:{index}"),
                )

        first = aggregator.prune_transient_state(
            datetime(2026, 10, 1, tzinfo=UTC), batch_size=2,
        )
        assert first["deleted_content_items"] == 2
        assert first["has_more"] is True
        assert aggregator.connection.execute("SELECT COUNT(*) FROM content_items").fetchone()[0] == 1

        second = aggregator.prune_transient_state(
            datetime(2026, 10, 1, tzinfo=UTC), batch_size=2,
        )
        assert second["deleted_content_items"] == 1
        assert second["has_more"] is False
        assert aggregator.connection.execute("SELECT COUNT(*) FROM content_items").fetchone()[0] == 0
    finally:
        aggregator.close()


def test_transient_pruning_preserves_permanent_topic_evidence(tmp_path: Path) -> None:
    aggregator = TopicAggregator(tmp_path / 'topics.sqlite')
    old = datetime(2026, 9, 25, tzinfo=UTC)
    timestamp = old.isoformat()
    try:
        with aggregator.connection as conn:
            for number in range(2):
                conn.execute('INSERT INTO content_items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                             (f'content:{number}', f'tweet:{number}', 'alice', 'alice', 'original', 'text', 'text', timestamp,
                              f'https://example.com/{number}', '{}', '{}', '{}', f'fingerprint:{number}'))
                conn.execute('INSERT INTO claims VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                             (f'claim:{number}', f'content:{number}', 'text', 'statement', '[]', '', '', '', 1.0, 1.0, timestamp))
            conn.execute("INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,seed_expires_at,matching_status,visibility,retention_tier) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                         ('topic:permanent', 'title', 'subject', '[]', 'event', timestamp, timestamp, timestamp, 'active', 'visible', 'permanent'))
            conn.execute('INSERT INTO topic_evidence VALUES(?,?)', ('topic:permanent', 'claim:0'))
        aggregator.prune_transient_state(old + timedelta(days=4))
        assert [row[0] for row in aggregator.connection.execute('SELECT content_item_id FROM content_items')] == ['content:0']
        assert aggregator.connection.execute('SELECT claim_id FROM topic_evidence').fetchone()[0] == 'claim:0'
    finally:
        aggregator.close()


def test_transient_pruning_preserves_audit_for_permanent_membership(tmp_path: Path) -> None:
    aggregator = TopicAggregator(tmp_path / 'topics.sqlite')
    old = datetime(2026, 9, 25, tzinfo=UTC)
    stamp = old.isoformat()
    try:
        with aggregator.connection as conn:
            conn.execute('INSERT INTO content_items VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                         ('content', 'tweet', 'alice', 'alice', 'original', 'text', 'text', stamp,
                          'https://example.com', '{}', '{}', '{}', 'fingerprint'))
            conn.execute('INSERT INTO claims VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                         ('claim', 'content', 'text', 'statement', '[]', '', '', '', 1.0, 1.0, stamp))
            for topic_id, tier, status in [('permanent', 'permanent', 'active'), ('transient', 'transient', 'archived')]:
                conn.execute("INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,seed_expires_at,last_evidence_at,matching_status,visibility,retention_tier) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                             (topic_id, topic_id, topic_id, '[]', 'event', stamp, stamp, stamp, stamp, status, 'hidden', tier))
            conn.execute('INSERT INTO memberships VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                         ('membership', 'claim', 'permanent', None, 'primary', 'new_fact', 1.0, 'test', 'test', stamp, None))
            conn.execute('INSERT INTO decision_audit VALUES(?,?,?,?,?,?,?,?,?,?)',
                         ('audit', 'batch', 'content', 'claim', 'attach', '["transient","permanent"]', '[]', '', 'test', stamp))
        aggregator.prune_transient_state(old + timedelta(days=4))
        assert aggregator.connection.execute('SELECT topic_id FROM topics').fetchone()[0] == 'permanent'
        assert aggregator.connection.execute('SELECT decision_id FROM decision_audit').fetchone()[0] == 'audit'
        plan = aggregator.connection.execute("EXPLAIN QUERY PLAN DELETE FROM decision_audit WHERE claim_id IN ('claim')").fetchall()
        assert any('idx_audit_claim' in str(tuple(row)) for row in plan)
    finally:
        aggregator.close()


def test_model_brief_writer_uses_litellm_master_key_for_a_local_proxy(monkeypatch) -> None:
    monkeypatch.delenv("HOTTOPIC_OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "upstream-key")
    monkeypatch.setenv("LITELLM_MASTER_KEY", "local-proxy-key")

    writer = ModelBriefWriter("odaily-gpt-writer", base_url="http://127.0.0.1:4000/v1")

    assert writer.api_key == "local-proxy-key"


def test_aggregator_connection_matches_the_shared_worker_lock_policy(tmp_path: Path) -> None:
    aggregator = TopicAggregator(tmp_path / "topics.sqlite")
    try:
        assert aggregator.connection.execute("PRAGMA busy_timeout").fetchone()[0] == 30000
        assert aggregator.connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert aggregator.connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        aggregator.close()


def test_model_brief_writer_uses_luna_without_reasoning() -> None:
    calls: list[dict[str, object]] = []

    class Cursor:
        def fetchone(self) -> dict[str, str]:
            return {"working_title": "Example topic"}

    class Connection:
        def execute(self, *_args, **_kwargs) -> Cursor:
            return Cursor()

    writer = ModelBriefWriter(
        "gpt-6-luna",
        fallback_model="gpt-6-luna",
        base_url="https://example.test/v1",
        api_key="test-key",
        max_attempts=1,
    )

    def post(request):
        payload = json.loads(request.data.decode("utf-8"))
        calls.append(payload)
        return {
            "choices": [{"message": {"content": json.dumps({
                "title": "Example topic",
                "brief": "A concise evidence-grounded brief.",
                "source_claim_ids": ["claim:1"],
            })}}]
        }

    writer._post_json = post  # type: ignore[method-assign]
    result = writer(
        Connection(),  # type: ignore[arg-type]
        "topic:1",
        datetime.now(UTC).isoformat(),
        [{"claim_id": "claim:1", "claim_text": "Example evidence", "tweet_id": "1"}],
    )

    assert result["source_claim_ids"] == ["claim:1"]
    assert [call["model"] for call in calls] == ["gpt-6-luna"]
    assert all(call["reasoning_effort"] == "none" for call in calls)
    prompt = calls[-1]["messages"][0]["content"]
    assert "不要加入编辑者自己的判断、免责声明或结论性提醒" in prompt
    assert "同一行情事实只保留一次" in prompt
    assert "必须分成 2 至 4 个自然段" in prompt


def test_semantic_reviewer_uses_luna_with_high_reasoning() -> None:
    calls: list[dict[str, object]] = []
    reviewer = TopicClaimReviewer(
        "gpt-6-luna",
        fallback_model="",
        reasoning_effort="high",
        base_url="https://example.test/v1",
        api_key="test-key",
        max_attempts=1,
    )

    def post(request):
        payload = json.loads(request.data.decode("utf-8"))
        calls.append(payload)
        return {
            "choices": [{"message": {"content": json.dumps({
                "reviews": [{"case_id": "case:1", "decision": "unrelated", "reason": "事件对象不同"}],
            })}}]
        }

    reviewer._post_json = post  # type: ignore[method-assign]
    result = reviewer([{
        "case_id": "case:1",
        "claim": {"text": "$GPU HBM demand rises"},
        "topic": {
            "title": "Aave collateral expansion",
            "canonical_subject": "$aave",
            "core_entities": ["Aave"],
            "event_or_issue": "collateral",
            "evidence": [],
        },
    }])

    assert result[0]["decision"] == "unrelated"
    assert calls[0]["model"] == "gpt-6-luna"
    assert calls[0]["reasoning_effort"] == "high"
    assert "共享一个资产名、合约、平台或引用关系不是 support 的充分条件" in calls[0]["messages"][0]["content"]
    assert "HBM、Micron、NVIDIA 或 GPU 供需" in calls[0]["messages"][0]["content"]


def test_semantic_reviewer_uses_luna_for_the_same_batch() -> None:
    calls: list[dict[str, object]] = []
    reviewer = TopicClaimReviewer(
        "gpt-6-luna",
        fallback_model="gpt-6-luna",
        reasoning_effort="high",
        base_url="https://example.test/v1",
        api_key="test-key",
        max_attempts=1,
    )

    def post(request):
        payload = json.loads(request.data.decode("utf-8"))
        calls.append(payload)
        return {
            "choices": [{"message": {"content": json.dumps({
                "reviews": [{
                    "case_id": "case:1",
                    "decision": "context",
                    "confidence": 0.91,
                    "reason": "只提供相关背景",
                }],
            })}}]
        }

    reviewer._post_json = post  # type: ignore[method-assign]
    result = reviewer([{"case_id": "case:1", "claim": {"text": "background"}, "topic": {
        "title": "Topic", "canonical_subject": "$TOPIC", "core_entities": [],
        "event_or_issue": "general", "evidence": [],
    }}])

    assert [call["model"] for call in calls] == ["gpt-6-luna"]
    assert result[0]["decision"] == "context"
    assert result[0]["model"] == "gpt-6-luna"
    assert result[0]["confidence"] == 0.91


def test_semantic_review_excludes_unrelated_claim_from_participants(tmp_path: Path) -> None:
    now = datetime(2026, 9, 30, tzinfo=UTC)

    class Reviewer:
        model = "gpt-6-luna"
        reasoning_effort = "high"

        def __call__(self, cases):
            return [
                {
                    "case_id": case["case_id"],
                    "decision": "unrelated" if any(word in case["claim"]["text"].lower() for word in ("hbm", "micron")) else "support",
                    "reason": "独立的芯片/内存事件" if "hbm" in case["claim"]["text"].lower() else "同一抵押品事件",
                }
                for case in cases
            ]

    def content(account: str, tweet_id: str, text: str, minutes: int) -> ContentItem:
        at = now + timedelta(minutes=minutes)
        return ContentItem(
            f"content:{tweet_id}", tweet_id, account, account, "original", text, text, at.isoformat(),
            f"https://x.com/{account}/status/{tweet_id}", {}, {}, {},
        )

    aggregator = TopicAggregator(tmp_path / "topics.sqlite", semantic_reviewer=Reviewer())
    try:
        result = aggregator.process_batch([
            content("aave_news", "1", "$AAVE expands collateral into tokenized stocks and $GPU infrastructure", 1),
            content("aave_update", "2", "$AAVE adds tokenized stocks and $GPU space infrastructure to collateral", 2),
            content("chip_news", "3", "$GPU HBM demand rises as Micron reports strong memory sales", 3),
        ], now + timedelta(minutes=5))

        assert result["metrics"]["semantic_review"]["unrelated"] == 0
        assert aggregator.connection.execute("SELECT COUNT(*) FROM topic_claim_reviews WHERE decision='unrelated'").fetchone()[0] == 0
        reconciled = aggregator.reconcile_recent_topics(now + timedelta(hours=1))

        review_rows = aggregator.connection.execute(
            "SELECT decision FROM topic_claim_reviews WHERE decision='unrelated'"
        ).fetchall()
        participants = {
            row["activity_account"]
            for row in aggregator.connection.execute("SELECT activity_account FROM topic_participations")
        }
        assert reconciled["semantic_review"]["unrelated"] == 1
        assert len(review_rows) == 1
        assert "chip_news" not in participants
        assert {"aave_news", "aave_update"} <= participants
        assert aggregator.connection.execute(
            "SELECT last_evidence_at FROM topics WHERE topic_id=("
            "SELECT topic_id FROM topic_participations WHERE activity_account='aave_update' LIMIT 1)"
        ).fetchone()[0] == (now + timedelta(minutes=2)).isoformat()
    finally:
        aggregator.close()


def test_model_brief_writer_removes_editor_meta_text_and_exact_duplicates() -> None:
    brief = ModelBriefWriter._clean_generated_brief(
        "QNT价格快速上涨。上述判断属于市场参与者对项目机制和前景的分析，并非已兑现的结果。"
        "市场参与者建议关注流动性，但这些内容并不构成确定性结论。QNT价格快速上涨。"
    )

    assert brief == "QNT价格快速上涨。市场参与者建议关注流动性。"


def test_model_brief_writer_removes_market_interpretation_disclaimer_tail() -> None:
    brief = ModelBriefWriter._clean_generated_brief(
        "围绕《Snowmoon》的叙事，有人进一步猜测 Vitalik 是在小说中伪装了一份隐私币白皮书，"
        "但这一说法来自市场参与者的解读。"
    )

    assert brief == "围绕《Snowmoon》的叙事，有人进一步猜测 Vitalik 是在小说中伪装了一份隐私币白皮书。"


def test_model_brief_writer_removes_plan_disclaimer_without_dropping_attribution() -> None:
    brief = ModelBriefWriter._clean_generated_brief(
        "项目方称PaperTrade计划开放交易。社区称两个钱包利用报价套利。"
        "上述上线安排、代币铸造和偿付规则属于项目方公布或社区转述的计划与参数，"
        "不应视为已全面上线后的实际结果。"
    )

    assert brief == "项目方称PaperTrade计划开放交易。社区称两个钱包利用报价套利。"


def test_model_brief_writer_formats_long_single_paragraph_without_rewriting() -> None:
    writer = ModelBriefWriter(
        "gpt-6-luna", fallback_model="", base_url="https://example.test/v1", api_key="test-key", max_attempts=1,
    )
    first = (
        "项目方公布交易机制，采用Hyperliquid的BBO中间价作为参考，由自身LP作为交易对手方。"
        "项目方预计在网络升级后开放前端交易，并提醒用户提前存入资金以避开拥堵。"
        "项目方还公布了单个仓位上限及市场各方向的短时持仓容量。"
    )
    second = (
        "社区称两个钱包在Hyperliquid进行大额交易，同时在PaperTrade建立多头仓位。"
        "相关用户描述了利用外部价格波动平仓获利的路径，并要求项目方修复报价机制。"
        "截至这条爆料发布时，项目方尚未确认相关钱包的交易行为。"
    )
    calls = []

    def post(request):
        calls.append(json.loads(request.data.decode("utf-8")))
        brief = first + second if len(calls) == 1 else first + "\n" + second
        return {"choices": [{"message": {"content": json.dumps({
            "title": "PaperTrade机制与社区爆料", "brief": brief, "source_claim_ids": ["claim:1"],
        }, ensure_ascii=False)}}]}

    writer._post_json = post  # type: ignore[method-assign]
    result = writer._write_with_model("gpt-6-luna", "prompt", {"working_title": "PaperTrade"}, [  # type: ignore[arg-type]
        {"claim_id": "claim:1"},
    ])

    assert result["brief"] == first + "\n" + second
    assert len(calls) == 2


def test_model_brief_writer_falls_back_when_formatter_rewrites_text() -> None:
    writer = ModelBriefWriter(
        "gpt-6-luna", fallback_model="", base_url="https://example.test/v1", api_key="test-key", max_attempts=1,
    )
    brief = "项目方公布交易机制、上线安排和代币规则。" * 8 + "社区用户提出报价套利指称。" * 8

    def post(_request):
        return {"choices": [{"message": {"content": json.dumps({"brief": "已改写的内容。"})}}]}

    writer._post_json = post  # type: ignore[method-assign]
    formatted = writer._format_generated_brief("gpt-6-luna", brief)

    assert len(formatted.splitlines()) >= 2
    assert formatted.replace("\n", "") == brief


def test_process_batch_rebuilds_retrieval_cache_after_transaction_rollback(tmp_path: Path) -> None:
    now = datetime(2026, 9, 25, tzinfo=UTC)
    aggregator = TopicAggregator(tmp_path / "topics.sqlite")

    def content(tweet_id: str, at: datetime) -> ContentItem:
        return ContentItem(
            content_item_id=f"tweet:{tweet_id}",
            tweet_id=tweet_id,
            activity_account=f"account_{tweet_id}",
            author=f"account_{tweet_id}",
            activity_type="original",
            content_text="$TEST launched",
            expanded_text="$TEST launched",
            created_at=at.isoformat(),
            source_url=f"https://x.com/account_{tweet_id}/status/{tweet_id}",
            metrics={},
            references={},
            raw_payload={},
        )

    original_refresh = aggregator._refresh_all_topics

    def fail_after_topic_state(_at: str, **_kwargs):
        raise RuntimeError("forced failure after topic cache update")

    aggregator._refresh_all_topics = fail_after_topic_state  # type: ignore[method-assign]
    try:
        try:
            aggregator.process_batch([content("1", now)], now)
        except RuntimeError as exc:
            assert str(exc) == "forced failure after topic cache update"
        else:
            raise AssertionError("the first batch should fail after the topic state is cached")

        assert aggregator.connection.execute("SELECT COUNT(*) FROM topics").fetchone()[0] == 0

        aggregator._refresh_all_topics = original_refresh  # type: ignore[method-assign]
        result = aggregator.process_batch([content("2", now + timedelta(seconds=1))], now + timedelta(seconds=1))

        assert result["metrics"]["create_seed_count"] == 1
        assert aggregator.connection.execute("SELECT COUNT(*) FROM topics").fetchone()[0] == 1
    finally:
        aggregator.close()


def test_process_batch_reuses_existing_seed_topic_when_cache_misses_it(tmp_path: Path) -> None:
    now = datetime(2026, 9, 25, tzinfo=UTC)
    aggregator = TopicAggregator(tmp_path / "topics.sqlite")
    payload = {
        "tweet_id": "1",
        "activity_type": "original",
        "author_screen_name": "account",
        "account_screen_name": "account",
        "created_at_iso": now.isoformat(),
        "text": "$TEST launched",
        "expanded_text": "$TEST launched",
    }
    item = ContentItem.from_any(payload)
    assert item is not None
    claim = aggregator._extract_claims(item)[0]
    aggregator._create_seed(claim, item, now.isoformat())
    aggregator.connection.commit()
    aggregator._retrieval_cache.clear()
    aggregator._feature_index.clear()

    try:
        result = aggregator.process_batch([payload], now + timedelta(seconds=1))

        assert result["metrics"]["create_seed_count"] == 1
        assert aggregator.connection.execute("SELECT COUNT(*) FROM topics").fetchone()[0] == 1
    finally:
        aggregator.close()


def test_event_identity_extracts_named_entities_and_launch_kind_from_ordinary_posts() -> None:
    announcement = {"claim_text": "Binance Wallet announced Pre-Access campaigns hosted by PancakeSwap."}
    follow_up = {"claim_text": "@BinanceWallet and @PancakeSwap introduced Pre-Access; Polymarket may be first."}

    announcement_identity = TopicAggregator._event_identity([announcement])
    follow_up_identity = TopicAggregator._event_identity([follow_up])

    assert {"binance", "pancakeswap"} <= announcement_identity.named_entities
    assert {"binancewallet", "pancakeswap"} <= follow_up_identity.named_entities
    assert TopicAggregator._event_kinds([announcement]) == {"launch"}
    assert TopicAggregator._event_kinds([follow_up]) == {"launch"}

    now = datetime.now(UTC)
    launch = profile(
        now,
        entities=set(),
        event_kinds=TopicAggregator._event_kinds([announcement]),
        participants={"official", "commentator"},
        identity=announcement_identity,
    )
    follow_up_topic = profile(
        now + timedelta(minutes=20),
        entities=set(),
        event_kinds=TopicAggregator._event_kinds([follow_up]),
        participants={"analyst"},
        identity=follow_up_identity,
    )
    assert TopicAggregator._topics_share_continuous_subject(launch, follow_up_topic) == (
        True,
        "shared named event identity=['binance', 'pancakeswap']; kind=launch",
    )


def test_non_asset_event_identity_rejects_weak_or_conflicting_matches() -> None:
    now = datetime.now(UTC)
    base = profile(
        now,
        entities={"binance", "pancakeswap", "binancewallet"},
        event_kinds={"launch"},
        participants={"one", "two"},
    )
    one_shared_entity = profile(
        now + timedelta(minutes=20),
        entities={"binance", "unrelatedproduct"},
        event_kinds={"launch"},
        participants={"three"},
    )
    different_event = profile(
        now + timedelta(minutes=20),
        entities={"binance", "pancakeswap", "binancewallet"},
        event_kinds={"listing"},
        participants={"three"},
    )
    conflicting_assets = profile(
        now + timedelta(minutes=20),
        entities={"binance", "pancakeswap", "binancewallet"},
        event_kinds={"launch"},
        participants={"three"},
        primary_assets={"otherasset"},
    )
    base["primary_assets"] = {"firstasset"}

    assert TopicAggregator._topics_share_continuous_subject(base, one_shared_entity)[0] is False
    assert TopicAggregator._topics_share_continuous_subject(base, different_event)[0] is False
    assert TopicAggregator._topics_share_continuous_subject(base, conflicting_assets)[0] is False


def test_asset_topic_does_not_merge_with_unanchored_named_event() -> None:
    now = datetime.now(UTC)
    qnt = profile(
        now,
        entities={"qnt", "binance", "wallet"},
        event_kinds={"launch"},
        participants={"qnt_account", "qnt_commentator"},
        primary_assets={"qnt"},
        identity=EventIdentity(
            frozenset({"asset:qnt"}),
            frozenset({"qnt", "binance", "wallet"}),
            frozenset({"qnt", "binance", "wallet"}),
            frozenset(),
            frozenset({"qnt", "binance", "wallet"}),
        ),
    )
    unrelated_wallet_event = profile(
        now + timedelta(minutes=20),
        entities={"binance", "wallet", "usdt"},
        event_kinds={"launch"},
        participants={"wallet_official"},
    )

    assert TopicAggregator._topics_share_continuous_subject(qnt, unrelated_wallet_event)[0] is False


def test_narrative_selection_drops_context_claims_for_competing_assets(tmp_path: Path) -> None:
    aggregator = TopicAggregator(tmp_path / "topics.sqlite")
    try:
        own = {
            "claim_id": "claim:qnt",
            "content_item_id": "content:qnt",
            "claim_text": "$QNT price rose sharply",
            "activity_account": "qnt_account",
            "created_at": "2026-09-28T00:00:00+00:00",
            "confidence": 1.0,
            "information_value": 1.0,
            "claim_kind": "reported_fact",
            "action_or_issue": "市场波动",
            "references_json": "{}",
            "tweet_id": "qnt",
        }
        competing = {
            **own,
            "claim_id": "claim:pha",
            "content_item_id": "content:pha",
            "claim_text": "$PHA, $NOM, $XPL and $RARE also rose",
            "activity_account": "market_account",
            "tweet_id": "pha",
            "context_only": True,
        }

        selected = aggregator._select_narrative_claims([own], [competing], {"qnt"})

        assert [row["claim_id"] for row in selected] == ["claim:qnt"]
    finally:
        aggregator.close()


def test_reconcile_recent_topics_merges_existing_non_asset_seeds(tmp_path: Path) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    aggregator = TopicAggregator(tmp_path / "topics.sqlite")
    try:
        seeds = [
            ("topic:announcement", "official", "Binance Wallet announced Pre-Access campaigns hosted by PancakeSwap."),
            ("topic:announcement", "commentator", "Binance and PancakeSwap launched Pre-Access for Binance Wallet users."),
            ("topic:announcement", "researcher", "PancakeSwap introduced Pre-Access through Binance Wallet."),
            ("topic:announcement", "trader", "Binance Wallet released the PancakeSwap Pre-Access campaign."),
            ("topic:follow-up", "analyst", "@BinanceWallet and @PancakeSwap introduced Pre-Access; Polymarket may be first."),
        ]
        created_topics: set[str] = set()
        with aggregator.connection:
            for index, (topic_id, account, text) in enumerate(seeds):
                item_id, claim_id = f"content:{index}", f"claim:{index}"
                at = (now + timedelta(minutes=index)).isoformat()
                aggregator.connection.execute(
                    "INSERT INTO content_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (item_id, f"tweet:{index}", account, account, "original", text, text, at,
                     f"https://x.com/{account}/status/{index}", "{}", "{}", "{}", f"fingerprint:{index}"),
                )
                aggregator.connection.execute(
                    "INSERT INTO claims VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (claim_id, item_id, text, "official_statement", "[]", "发布/上线", "", "", 1.0, 1.0, at),
                )
                if topic_id not in created_topics:
                    aggregator.connection.execute(
                        "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
                        "seed_expires_at,last_evidence_at,last_participation_at,matching_status,visibility,identity_revision,participant_count_1h,"
                        "participant_count_6h,participant_count_24h,participant_velocity,hotness_score,retention_tier) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (topic_id, text, text, "[]", "发布/上线", at, at, (now + timedelta(hours=24)).isoformat(), at, at,
                         "seed", "visible", 1, 0, 0, 0, 0.0, 0.0, "transient"),
                    )
                    created_topics.add(topic_id)
                aggregator.connection.execute(
                    "INSERT INTO memberships VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (stable_id("membership", claim_id, topic_id), claim_id, topic_id, None, "primary", "new_fact", 1.0, "test", "test", at, None),
                )
                aggregator.connection.execute(
                    "INSERT INTO topic_participations VALUES (?,?,?,?)",
                    (topic_id, account, at, item_id),
                )
                aggregator._update_retrieval(topic_id, at)

        result = aggregator.reconcile_recent_topics(now + timedelta(minutes=5))

        assert result["topic_merges"]
        assert aggregator.connection.execute(
            "SELECT COUNT(*) FROM topics WHERE matching_status='active'"
        ).fetchone()[0] == 1
        assert aggregator.connection.execute(
            "SELECT COUNT(*) FROM topic_participations WHERE topic_id=("
            "SELECT topic_id FROM topics WHERE matching_status='active')"
        ).fetchone()[0] == 5
    finally:
        aggregator.close()


def test_reconcile_reviews_existing_memberships_before_merging(tmp_path: Path) -> None:
    now = datetime(2026, 9, 30, tzinfo=UTC)

    class Reviewer:
        model = "gpt-6-luna"
        reasoning_effort = "high"

        def __call__(self, cases):
            return [
                {
                    "case_id": case["case_id"],
                    "decision": "unrelated" if "Micron" in case["claim"]["text"] else "support",
                    "reason": "独立的内存事件" if "Micron" in case["claim"]["text"] else "同一主线",
                }
                for case in cases
            ]

    aggregator = TopicAggregator(tmp_path / "topics.sqlite", semantic_reviewer=Reviewer())
    try:
        def insert_topic(topic_id: str, account: str, text: str, index: int) -> None:
            item_id, claim_id = f"content:{index}", f"claim:{index}"
            at = (now + timedelta(minutes=index)).isoformat()
            aggregator.connection.execute(
                "INSERT INTO content_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (item_id, f"tweet:{index}", account, account, "original", text, text, at,
                 f"https://x.com/{account}/status/{index}", "{}", "{}", "{}", f"fingerprint:{index}"),
            )
            aggregator.connection.execute(
                "INSERT INTO claims VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (claim_id, item_id, text, "official_statement", "[]", "发布/上线", "", "", 1.0, 1.0, at),
            )
            aggregator.connection.execute(
                "INSERT OR IGNORE INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
                "seed_expires_at,last_evidence_at,last_participation_at,matching_status,visibility,identity_revision,participant_count_1h,"
                "participant_count_6h,participant_count_24h,participant_velocity,hotness_score,retention_tier) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (topic_id, text, text, "[]", "发布/上线", at, at, (now + timedelta(hours=24)).isoformat(), at, at,
                 "seed", "hidden", 1, 0, 0, 0, 0.0, 0.0, "transient"),
            )
            aggregator.connection.execute(
                "INSERT INTO memberships VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (stable_id("membership", claim_id, topic_id), claim_id, topic_id, None, "primary", "new_fact", 1.0, "test", "test", at, None),
            )
            aggregator.connection.execute(
                "INSERT INTO topic_participations VALUES (?,?,?,?)",
                (topic_id, account, at, item_id),
            )
            aggregator._update_retrieval(topic_id, at)

        with aggregator.connection:
            insert_topic("topic:main", "a", "$GPU launch on Aave collateral", 1)
            insert_topic("topic:main", "b", "$GPU launch on Aave collateral", 2)
            insert_topic("topic:main", "c", "$GPU launch on Aave collateral", 3)
            insert_topic("topic:main", "d", "$GPU launch on Aave collateral", 4)
            insert_topic("topic:main", "e", "$GPU launch on Aave collateral", 5)
            insert_topic("topic:other", "micron", "Micron HBM memory sales launch", 6)

        result = aggregator.reconcile_recent_topics(now + timedelta(minutes=10))

        assert result["semantic_review"]["unrelated"] == 1
        assert not result["topic_merges"]
        assert aggregator.connection.execute(
            "SELECT COUNT(*) FROM topics WHERE matching_status IN ('seed','active')"
        ).fetchone()[0] == 2
    finally:
        aggregator.close()


def test_topic_claim_review_migrates_legacy_input_fingerprint(tmp_path: Path) -> None:
    database = tmp_path / "topics.sqlite"
    current = TopicAggregator(database)
    current.close()

    connection = sqlite3.connect(database)
    try:
        connection.executescript(
            """
            DROP TABLE topic_claim_reviews;
            CREATE TABLE topic_claim_reviews (
              claim_id TEXT NOT NULL,
              topic_id TEXT NOT NULL,
              decision TEXT NOT NULL,
              reason TEXT NOT NULL,
              model TEXT NOT NULL,
              reasoning_effort TEXT NOT NULL,
              input_fingerprint TEXT NOT NULL,
              reviewed_at TEXT NOT NULL,
              error TEXT,
              PRIMARY KEY(claim_id, topic_id)
            );
            """
        )
        connection.commit()
    finally:
        connection.close()

    aggregator = TopicAggregator(database)
    try:
        columns = {
            row["name"] for row in aggregator.connection.execute("PRAGMA table_info(topic_claim_reviews)")
        }
        assert "input_hash" in columns
        assert "input_fingerprint" not in columns
        assert "confidence" in columns
    finally:
        aggregator.close()


def test_lifecycle_qualifies_accounts_sharing_an_exact_contract(tmp_path: Path) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    aggregator = TopicAggregator(tmp_path / "topics.sqlite")
    topic_id = "topic:truman"
    contract = "0xabffa443547b34ab6c3b3173d26e233900527777"
    posts = [
        ("alpha", f"$TRUMAN is an AI world experiment {contract}"),
        ("bravo", f"$TRUMAN has a fixed CA {contract}"),
        ("charlie", f"Watching $TRUMAN at {contract}"),
        ("delta", f"The AI project contract is {contract}"),
        ("echo", f"This is the same BSC address: {contract}"),
    ]
    try:
        with aggregator.connection:
            for index, (account, text) in enumerate(posts):
                item_id, claim_id = f"content:{index}", f"claim:{index}"
                at = (now + timedelta(minutes=index)).isoformat()
                aggregator.connection.execute(
                    "INSERT INTO content_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (item_id, f"tweet:{index}", account, account, "original", text, text, at,
                     f"https://x.com/{account}/status/{index}", "{}", "{}", "{}", f"fingerprint:{index}"),
                )
                aggregator.connection.execute(
                    "INSERT INTO claims VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (claim_id, item_id, text, "reported_fact", "[]", "AI/模型", "", "", 1.0, 1.0, at),
                )
                aggregator.connection.execute(
                    "INSERT OR IGNORE INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
                    "seed_expires_at,last_evidence_at,last_participation_at,matching_status,visibility,identity_revision,participant_count_1h,"
                    "participant_count_6h,participant_count_24h,participant_velocity,hotness_score,retention_tier) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (topic_id, "$TRUMAN", "$truman", "[]", "AI/模型", now.isoformat(), now.isoformat(),
                     (now + timedelta(hours=24)).isoformat(), at, at, "seed", "hidden", 1, 0, 0, 0, 0.0, 0.0, "transient"),
                )
                aggregator.connection.execute(
                    "INSERT INTO memberships VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (stable_id("membership", claim_id, topic_id), claim_id, topic_id, None, "primary", "new_fact", 1.0, "test", "test", at, None),
                )
                aggregator.connection.execute(
                    "INSERT INTO topic_participations VALUES (?,?,?,?)",
                    (topic_id, account, at, item_id),
                )

        assessment = aggregator._assess_topic(topic_id, now + timedelta(minutes=5))

        assert assessment.event_anchor == f"contract:{contract}"
        assert assessment.qualified_accounts == {account for account, _ in posts}
        assert assessment.qualifies is True
        aggregator._refresh_all_topics((now + timedelta(minutes=5)).isoformat())
        assert aggregator.connection.execute(
            "SELECT matching_status FROM topics WHERE topic_id=?", (topic_id,)
        ).fetchone()[0] == "active"
        assert aggregator.connection.execute(
            "SELECT retention_tier,participant_count_24h FROM topics WHERE topic_id=?", (topic_id,)
        ).fetchone()["retention_tier"] == "permanent"

        one_hour_edge = now + timedelta(hours=1, minutes=4)
        aggregator._refresh_all_topics(one_hour_edge.isoformat())
        row = aggregator.connection.execute(
            "SELECT participant_count_1h,participant_count_6h FROM topics WHERE topic_id=?", (topic_id,)
        ).fetchone()
        assert (row["participant_count_1h"], row["participant_count_6h"]) == (1, 5)
        aggregator._refresh_all_topics((one_hour_edge + timedelta(microseconds=2)).isoformat())
        assert aggregator.connection.execute(
            "SELECT participant_count_1h FROM topics WHERE topic_id=?", (topic_id,)
        ).fetchone()[0] == 0

        six_hour_edge = now + timedelta(hours=6, minutes=4)
        aggregator._refresh_all_topics(six_hour_edge.isoformat())
        assert aggregator.connection.execute(
            "SELECT participant_count_6h FROM topics WHERE topic_id=?", (topic_id,)
        ).fetchone()[0] == 1
        aggregator._refresh_all_topics((six_hour_edge + timedelta(microseconds=2)).isoformat())
        assert aggregator.connection.execute(
            "SELECT participant_count_6h FROM topics WHERE topic_id=?", (topic_id,)
        ).fetchone()[0] == 0

        day_edge = now + timedelta(hours=24, minutes=4)
        day_transition = aggregator._refresh_all_topics(day_edge.isoformat())
        assert aggregator.connection.execute(
            "SELECT participant_count_24h FROM topics WHERE topic_id=?", (topic_id,)
        ).fetchone()[0] == 1
        assert topic_id in day_transition["affected_topic_ids"]
        aggregator._refresh_all_topics((day_edge + timedelta(microseconds=2)).isoformat())
        assert aggregator.connection.execute(
            "SELECT matching_status,participant_count_24h FROM topics WHERE topic_id=?", (topic_id,)
        ).fetchone()["matching_status"] == "archived"
        row = aggregator.connection.execute("SELECT retention_tier FROM topics WHERE topic_id=?", (topic_id,)).fetchone()
        assert row["retention_tier"] == "permanent"
    finally:
        aggregator.close()


def test_lifecycle_refresh_processes_a_bounded_due_page(tmp_path: Path) -> None:
    now = datetime(2026, 9, 30, tzinfo=UTC)
    aggregator = TopicAggregator(tmp_path / "topics.sqlite")
    try:
        with aggregator.connection:
            aggregator.connection.executemany(
                "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,"
                "seed_expires_at,matching_status,visibility) VALUES(?,?,?,?,?,?,?,?,?,?)",
                [
                    (f"topic:{index:04d}", "Seed", "Seed", "[]", "event", now.isoformat(), now.isoformat(),
                     (now + timedelta(days=1)).isoformat(), "seed", "hidden")
                    for index in range(301)
                ],
            )

        first = aggregator._refresh_all_topics(now.isoformat())
        second = aggregator._refresh_all_topics((now + timedelta(minutes=1)).isoformat())

        assert first["refreshed_count"] == 200
        assert second["refreshed_count"] == 101
        assert aggregator.connection.execute(
            "SELECT COUNT(*) FROM topics WHERE lifecycle_refresh_at IS NULL"
        ).fetchone()[0] == 0
    finally:
        aggregator.close()


def test_lifecycle_refresh_schema_migrates_existing_topic_table(tmp_path: Path) -> None:
    database = tmp_path / "topics.sqlite"
    initial = TopicAggregator(database)
    initial.close()
    legacy = sqlite3.connect(database)
    try:
        legacy.execute("DROP INDEX idx_topic_lifecycle_due")
        legacy.execute("ALTER TABLE topics DROP COLUMN lifecycle_refresh_at")
        legacy.commit()
    finally:
        legacy.close()

    migrated = TopicAggregator(database)
    try:
        columns = {row["name"] for row in migrated.connection.execute("PRAGMA table_info(topics)")}
        indexes = {row["name"] for row in migrated.connection.execute("PRAGMA index_list(topics)")}
        assert "lifecycle_refresh_at" in columns
        assert "idx_topic_lifecycle_due" in indexes
    finally:
        migrated.close()


def test_unreviewed_review_targets_filters_expired_and_old_claims_newest_first(tmp_path: Path) -> None:
    now = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
    aggregator = TopicAggregator(tmp_path / "topics.sqlite", semantic_review_max_age_hours=24.0)
    try:
        with aggregator.connection:
            aggregator.connection.executemany(
                "INSERT INTO content_items(content_item_id,tweet_id,activity_account,author,activity_type,"
                "content_text,expanded_text,created_at,source_url,metrics_json,references_json,raw_payload_json,fingerprint) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (f"ci:{i}", str(i), f"u{i}", f"u{i}", "original", f"t{i}", f"t{i}", ts, f"https://x.com/u{i}/status/{i}", "{}", "{}", "{}", f"fp{i}")
                    for i, ts in (
                        (1, (now - timedelta(hours=30)).isoformat()),
                        (2, (now - timedelta(hours=3)).isoformat()),
                        (3, (now - timedelta(hours=1)).isoformat()),
                        (4, (now - timedelta(hours=2)).isoformat()),
                    )
                ],
            )
            aggregator.connection.executemany(
                "INSERT INTO claims(claim_id,content_item_id,claim_text,claim_kind,entities_json,action_or_issue,"
                "stance,evidence_span,confidence,information_value,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (f"cl:{i}", f"ci:{i}", f"claim {i}", "fact", "[]", "evt", "neutral", f"claim {i}", 1.0, 1.0, ts)
                    for i, ts in (
                        (1, (now - timedelta(hours=30)).isoformat()),
                        (2, (now - timedelta(hours=3)).isoformat()),
                        (3, (now - timedelta(hours=1)).isoformat()),
                        (4, (now - timedelta(hours=2)).isoformat()),
                    )
                ],
            )
            aggregator.connection.executemany(
                "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,"
                "started_at,first_seen_at,seed_expires_at,matching_status,visibility) VALUES(?,?,?,?,?,?,?,?,?,?)",
                [
                    ("topic:expired", "Expired", "Expired", "[]", "evt", (now - timedelta(hours=30)).isoformat(),
                     (now - timedelta(hours=30)).isoformat(), (now - timedelta(hours=1)).isoformat(), "seed", "hidden"),
                    ("topic:fresh", "Fresh", "Fresh", "[]", "evt", (now - timedelta(hours=3)).isoformat(),
                     (now - timedelta(hours=3)).isoformat(), (now + timedelta(hours=21)).isoformat(), "seed", "hidden"),
                ],
            )
            aggregator.connection.executemany(
                "INSERT INTO memberships(membership_id,claim_id,topic_id,topic_role,role,match_score,decision_source,decision_reason,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                [
                    ("m:1", "cl:1", "topic:fresh", "primary", "new_fact", 1.0, "test", "old claim", (now - timedelta(hours=30)).isoformat()),
                    ("m:2", "cl:2", "topic:fresh", "primary", "new_fact", 1.0, "test", "fresh 3h", (now - timedelta(hours=3)).isoformat()),
                    ("m:3", "cl:3", "topic:fresh", "primary", "new_fact", 1.0, "test", "fresh 1h", (now - timedelta(hours=1)).isoformat()),
                    ("m:4", "cl:4", "topic:expired", "primary", "new_fact", 1.0, "test", "expired topic", (now - timedelta(hours=2)).isoformat()),
                ],
            )

        targets = aggregator._unreviewed_review_targets({"topic:expired", "topic:fresh"}, limit=1, at=now)
        assert targets == {("cl:3", "topic:fresh")}
        assert aggregator._count_pending_claim_reviews(at=now) == 2
    finally:
        aggregator.close()


def test_review_memberships_runs_chunks_in_parallel_and_isolates_errors(tmp_path: Path) -> None:
    import threading

    now = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
    barrier = threading.Barrier(2, timeout=3.0)

    def reviewer(cases):
        barrier.wait()
        if any(case["claim_id"] == "cl:1" for case in cases):
            raise RuntimeError("simulated timeout")
        return [
            {"case_id": case["case_id"], "decision": "context", "confidence": 0.8, "reason": "ok"}
            for case in cases
        ]

    aggregator = TopicAggregator(
        tmp_path / "topics.sqlite",
        semantic_reviewer=reviewer,
        semantic_review_batch_size=1,
        semantic_review_workers=2,
        inline_semantic_review=False,
    )
    try:
        with aggregator.connection:
            aggregator.connection.execute(
                "INSERT INTO topics(topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,"
                "started_at,first_seen_at,seed_expires_at,matching_status,visibility) VALUES(?,?,?,?,?,?,?,?,?,?)",
                ("topic:1", "Fresh", "Fresh", "[]", "evt", now.isoformat(), now.isoformat(), (now + timedelta(hours=24)).isoformat(), "seed", "hidden"),
            )
            for idx in (1, 2):
                aggregator.connection.execute(
                    "INSERT INTO content_items(content_item_id,tweet_id,activity_account,author,activity_type,"
                    "content_text,expanded_text,created_at,source_url,metrics_json,references_json,raw_payload_json,fingerprint) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (f"ci:{idx}", str(idx), f"u{idx}", f"u{idx}", "original", f"t{idx}", f"t{idx}", now.isoformat(), f"https://x.com/u{idx}/status/{idx}", "{}", "{}", "{}", f"fp{idx}"),
                )
                aggregator.connection.execute(
                    "INSERT INTO claims(claim_id,content_item_id,claim_text,claim_kind,entities_json,action_or_issue,"
                    "stance,evidence_span,confidence,information_value,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (f"cl:{idx}", f"ci:{idx}", f"claim {idx}", "fact", "[]", "evt", "neutral", f"claim {idx}", 1.0, 1.0, now.isoformat()),
                )
                aggregator.connection.execute(
                    "INSERT INTO memberships(membership_id,claim_id,topic_id,topic_role,role,match_score,decision_source,decision_reason,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (f"m:{idx}", f"cl:{idx}", "topic:1", "primary", "new_fact", 1.0, "test", "test", now.isoformat()),
                )

        result = aggregator.run_semantic_review_once(now)
        assert result["model_calls"] == 2
        assert result["fallback"] == 1
        assert result["context"] == 1
        rows = {
            row["claim_id"]: (row["decision"], row["error"])
            for row in aggregator.connection.execute("SELECT claim_id, decision, error FROM topic_claim_reviews")
        }
        assert rows["cl:1"][0] == "support" and "simulated timeout" in rows["cl:1"][1]
        assert rows["cl:2"] == ("context", None)
    finally:
        aggregator.close()


def test_source_discovery_classify_profile_resolves_api_key(monkeypatch) -> None:
    from packages.hottopic import source_discovery

    captured: list[tuple[str, str | None]] = []

    class FakeAnalyzer:
        def __init__(self, *, primary_model, fallback_model, base_url, api_key=None):
            captured.append((base_url, api_key))
            self.base_url = base_url
            self.api_key = api_key or "local-fallback"
            self.timeout = 5.0

        def _post_json(self, _base_url, _api_key, _body, _timeout):
            return {
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "spreads_event": False,
                            "suitable": False,
                            "reason": "insufficient evidence",
                            "evidence_urls": [],
                        })
                    }
                }]
            }

    monkeypatch.setattr(source_discovery, "XAgentAnalyzer", FakeAnalyzer)
    monkeypatch.delenv("HOTTOPIC_SOURCE_PROFILE_API_KEY", raising=False)
    monkeypatch.setenv("HOTTOPIC_OPENAI_API_KEY", "external-hottopic-key")
    monkeypatch.setenv("ODAILY_LLM_API_KEY", "local-litellm-key")
    monkeypatch.setenv("HOTTOPIC_SOURCE_PROFILE_MODEL", "gemini-2.5-flash-lite")

    posts = [{"url": "https://x.com/a/status/1", "posted_at": "2026-12-21T00:00:00+00:00", "text": "hello"}]
    topic = {"title": "Event"}
    evidence = {"text": "seed"}

    monkeypatch.setenv("HOTTOPIC_SOURCE_PROFILE_BASE_URL", "https://ai.api.tm/v1/")
    source_discovery._classify_profile(evidence, posts, topic)

    monkeypatch.setenv("HOTTOPIC_SOURCE_PROFILE_API_KEY", "dedicated-profile-key")
    source_discovery._classify_profile(evidence, posts, topic)

    monkeypatch.delenv("HOTTOPIC_SOURCE_PROFILE_API_KEY", raising=False)
    monkeypatch.setenv("HOTTOPIC_SOURCE_PROFILE_BASE_URL", "http://127.0.0.1:4000/v1")
    source_discovery._classify_profile(evidence, posts, topic)

    assert captured == [
        ("https://ai.api.tm/v1", "external-hottopic-key"),
        ("https://ai.api.tm/v1", "dedicated-profile-key"),
        ("http://127.0.0.1:4000/v1", None),
    ]


def test_source_discovery_respects_enabled_flag(monkeypatch) -> None:
    from packages.hottopic import source_discovery

    monkeypatch.delenv("HOTTOPIC_SOURCE_DISCOVERY_ENABLED", raising=False)
    assert source_discovery.is_source_discovery_enabled() is True

    for disabled_value in ("false", "0", "off"):
        monkeypatch.setenv("HOTTOPIC_SOURCE_DISCOVERY_ENABLED", disabled_value)
        assert source_discovery.is_source_discovery_enabled() is False

    for enabled_value in ("true", "1"):
        monkeypatch.setenv("HOTTOPIC_SOURCE_DISCOVERY_ENABLED", enabled_value)
        assert source_discovery.is_source_discovery_enabled() is True

    monkeypatch.setenv("HOTTOPIC_SOURCE_DISCOVERY_ENABLED", "false")
    monkeypatch.setenv("HOTTOPIC_GROK_SOURCE_WEBHOOK_URL", "https://routine.example.test/grok")
    monkeypatch.setenv("HOTTOPIC_GROK_SOURCE_WEBHOOK_KEY", "test")

    discovery = source_discovery.HotspotSourceDiscovery(schema="hottopic", settings=None)
    monkeypatch.setattr(discovery, "_connection", lambda: (_ for _ in ()).throw(AssertionError("should not connect")))
    monkeypatch.setattr(
        source_discovery.requests,
        "post",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("should not post webhook")),
    )
    discovery.dispatch_one()
