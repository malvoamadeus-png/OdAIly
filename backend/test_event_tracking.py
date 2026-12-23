from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from packages.hottopic.capture import AccountRow, ContentItem
from packages.hottopic.event_tracking import EventModelResult, EventTracker, OpenAIEventTrackingAI
from packages.hottopic.service import open_worker_database
from packages.hottopic.topic_aggregator import TopicAggregator


class Clock:
    def __init__(self) -> None:
        self.value = datetime(2026, 9, 28, 8, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.value

    def advance(self, **kwargs: int) -> None:
        self.value += timedelta(**kwargs)


class FakeDispatcher:
    def __init__(self) -> None:
        self.next_task_id = 41
        self.created: list[dict[str, Any]] = []
        self.submitted: list[tuple[int, str]] = []
        self.statuses: dict[int, str] = {}
        self.dismissed: list[str] = []

    def ensure_task(self, **kwargs: Any) -> int:
        task_id = self.next_task_id
        self.next_task_id += 1
        self.created.append(kwargs)
        self.statuses[task_id] = "judged"
        return task_id

    def submit(self, *, task_id: int, tweet_id: str) -> None:
        self.submitted.append((task_id, tweet_id))

    def task_status(self, task_id: int) -> str | None:
        return self.statuses.get(task_id)

    def dismiss_event_tasks(self, *, event_id: str, dismissed_at: str, dismissed_by: str) -> dict[str, Any]:
        self.dismissed.append(event_id)
        return {"cancelledTaskIds": [], "publishedTaskIds": [], "terminalTaskIds": []}


class FakeFeedWriter:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def upsert_auto_newsflash_event(self, **kwargs: Any) -> None:
        self.events.append(kwargs)


class FakeAI:
    def __init__(
        self,
        *,
        include_citations: bool = True,
        prefix_discovery: bool = False,
        include_third_party: bool = False,
        fail_discovery: bool = False,
    ) -> None:
        self.include_citations = include_citations
        self.prefix_discovery = prefix_discovery
        self.include_third_party = include_third_party
        self.fail_discovery = fail_discovery
        self.web_search_calls = 0

    @staticmethod
    def _result(text: str, *, model: str, citations: list[str] | None = None, tool_calls: list[dict[str, Any]] | None = None) -> EventModelResult:
        return EventModelResult(
            text=text,
            model=model,
            usage={"input_tokens": 11, "output_tokens": 7, "total_tokens": 18},
            duration_ms=4.0,
            raw_payload={},
            citations=citations or [],
            tool_calls=tool_calls or [],
        )

    def generate_json(self, *, model: str, prompt: str) -> EventModelResult:
        if "新闻值班追踪判断器" in prompt:
            topics = json.loads(prompt.rsplit("输入热点：", 1)[1])
            decisions = [
                {
                    "topic_id": topic["topic_id"],
                    "decision": "track",
                    "reader_value": "asset_trading",
                    "tracking_type": "security_asset_incident",
                    "event_identity": "GIWA fake bridge security incident",
                    "confirmed_facts": ["GIWA 已确认假链与假桥风险"],
                    "unconfirmed_claims": ["损失范围仍在核验"],
                    "reason": "官方仍会披露资金追踪与补偿进展",
                    "official_response_hypothesis": {
                        "entities": ["GIWA"],
                        "why_likely": "项目方正在调查并需要向用户说明处置",
                        "next_information": "资金追踪、影响范围与补偿安排",
                    },
                    "recommended_initial_window_hours": 72,
                    "stop_conditions": ["事件解决", "24 小时无实质官方进展"],
                    "confidence": 0.92,
                }
                for topic in topics
            ]
            return self._result(json.dumps(decisions, ensure_ascii=False), model=model)
        if "事件账号帖子进展判断器" in prompt:
            return self._result(
                json.dumps(
                    {
                        "classification": "material_progress",
                        "news_type": "onchain",
                        "fact_summary": "GIWA 公布了新的涉案资金冻结进展。",
                        "difference_from_timeline": "此前只确认假桥风险，本帖首次确认冻结处置。",
                        "confirmed_facts": ["已冻结部分涉案资金"],
                        "unconfirmed_claims": ["最终补偿范围尚未公布"],
                        "confidence": 0.96,
                        "reason": "新增了影响用户资产处置的官方事实。",
                    },
                    ensure_ascii=False,
                ),
                model=model,
            )
        if "X 账号身份判断器" in prompt:
            accounts = json.loads(prompt.rsplit("账号简介与近期原创帖子：", 1)[1])
            decisions = []
            for account in accounts:
                official = account["handle"].lower() == "giwaofficial"
                decisions.append({
                    "handle": account["handle"],
                    "decision": "subject" if official else "third_party",
                    "entity": "GIWA" if official else account["display_name"],
                    "role": "official_project" if official else "third_party",
                    "reason": "项目官方账号" if official else "第三方观察账号",
                })
            return self._result(json.dumps({"accounts": decisions}, ensure_ascii=False), model=model)
        raise AssertionError(f"unexpected prompt: {prompt[:80]}")

    def web_search_json(self, *, model: str, prompt: str) -> EventModelResult:
        self.web_search_calls += 1
        if self.fail_discovery:
            raise RuntimeError("search request failed")
        accounts = [
            {
                "handle": "lookonchain",
                "display_name": "Lookonchain",
                "official_entity": "Lookonchain",
                "official_relation": "official_project",
                "role": "third-party observer",
                "x_profile_url": "https://x.com/lookonchain",
                "official_evidence": "不是事件主体",
                "official_evidence_urls": ["https://lookonchain.com"],
                "person_involvement": "",
            },
            {
                "handle": "GIWAofficial",
                "display_name": "GIWA",
                "official_entity": "GIWA",
                "official_relation": "official_project",
                "role": "事件主体会继续发布调查与资金处置进展",
                "x_profile_url": "https://x.com/GIWAofficial",
                "official_evidence": "官网与本次 Web Search 结果将该账号列为项目官方账号",
                "official_evidence_urls": ["https://giwa.example/official-x"],
                "person_involvement": "",
            },
        ]
        if not self.include_third_party:
            accounts = accounts[1:]
        discovery_text = json.dumps({"accounts": accounts, "reason": "候选账号可能提供事件后续"}, ensure_ascii=False)
        if self.prefix_discovery:
            discovery_text = "我会先核验事件主体的官方账号。\n" + discovery_text
        return self._result(
            discovery_text,
            model=model,
            citations=["https://giwa.example/official-x"] if self.include_citations else [],
            tool_calls=[{"type": "web_search_call", "id": "ws_1"}],
        )


def _seed_topic(connection, clock: Clock, topic_id: str = "topic:giwa") -> None:
    now = clock().isoformat()
    with connection:
        connection.execute(
            """
            INSERT INTO topics(
              topic_id,working_title,canonical_subject,core_entities_json,event_or_issue,started_at,first_seen_at,
              seed_expires_at,matching_status,visibility,identity_revision,participant_count_1h,participant_count_6h,
              participant_count_24h,participant_velocity,hotness_score,retention_tier
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                topic_id, "GIWA 假桥资金风险", "GIWA 假桥资金风险", json.dumps(["GIWA", "$FAKER"]), "security incident",
                now, now, (clock() + timedelta(hours=2)).isoformat(), "active", "visible", 1, 3, 4, 5, 1.0, 9.0, "permanent",
            ),
        )


def _tracker(
    tmp_path: Path,
    *,
    ai: FakeAI | None = None,
    feed_writer: FakeFeedWriter | None = None,
) -> tuple[EventTracker, Any, Clock, FakeDispatcher]:
    database_path = tmp_path / "hottopic.sqlite"
    aggregator = TopicAggregator(database_path)
    aggregator.close()
    connection = open_worker_database(database_path)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS hottopic_inbox(tweet_id TEXT PRIMARY KEY,screen_name_lower TEXT,payload_json TEXT,collected_at TEXT,processed_at TEXT,error TEXT)"
    )
    clock = Clock()
    dispatcher = FakeDispatcher()
    tracker = EventTracker(
        connection,
        primary_database_path=tmp_path / "odaily.sqlite",
        ai=ai or FakeAI(),
        dispatcher=dispatcher,
        feed_writer=feed_writer,
        account_identity_fetcher=lambda handle: {
            "status": "succeeded",
            "profile": {
                "handle": handle,
                "display_name": "GIWA" if handle.lower() == "giwaofficial" else handle,
                "bio": "Official project account" if handle.lower() == "giwaofficial" else "Third-party observer",
                "posts": [{"tweet_id": "1", "text": "We continue investigating the bridge incident."}],
            },
        },
        now=clock,
    )
    return tracker, connection, clock, dispatcher


def _official_update(clock: Clock, tweet_id: str = "official-progress") -> ContentItem:
    return ContentItem(
        account_screen_name="GIWAofficial",
        account_name="GIWA",
        tweet_id=tweet_id,
        activity_type="original",
        author_screen_name="GIWAofficial",
        author_name="GIWA",
        created_at=clock().strftime("%a %b %d %H:%M:%S +0000 %Y"),
        created_at_iso=clock().isoformat(),
        url=f"https://x.com/GIWAofficial/status/{tweet_id}",
        text="We froze a portion of the funds and continue the investigation.",
        expanded_text="We froze a portion of the funds and continue the investigation.",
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


def test_event_account_rate_limit_uses_retry_after_without_shared_pause(tmp_path: Path) -> None:
    tracker, connection, clock, _dispatcher = _tracker(tmp_path)
    now_text = clock().isoformat()
    account = AccountRow("GIWAofficial", "GIWA", "", 0, 0, False, "https://x.com/GIWAofficial")
    try:
        connection.execute(
            "INSERT INTO event_tracking_accounts(handle_lower,screen_name,official_entity,official_relation,status,next_due_at,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            ("giwaofficial", "GIWAofficial", "GIWA", "official_project", "active", now_text, now_text, now_text),
        )

        tracker._store_event_poll(
            account,
            [],
            {"kind": "rate_limited", "error": "HTTP Error 429", "retry_after_seconds": 300},
        )

        row = connection.execute(
            "SELECT next_due_at,consecutive_failures FROM event_tracking_accounts WHERE handle_lower='giwaofficial'"
        ).fetchone()
        assert datetime.fromisoformat(row["next_due_at"]) == clock() + timedelta(minutes=5)
        assert row["consecutive_failures"] == 1
    finally:
        tracker.close()
        connection.close()


def test_official_only_discovery_material_progress_outbox_and_silence_lifecycle(tmp_path: Path) -> None:
    feed_writer = FakeFeedWriter()
    tracker, connection, clock, dispatcher = _tracker(tmp_path, feed_writer=feed_writer)
    try:
        _seed_topic(connection, clock)
        assert tracker.observe_topics(["topic:giwa"]) == {"assessed": 1, "tracked": 1, "failed": 0}
        assert len(feed_writer.events) == 1
        assert feed_writer.events[0]["title"] == "GIWA fake bridge security incident"
        assert feed_writer.events[0]["occurred_at"] == clock()
        tracker.observe_topics(["topic:giwa"])
        assert len(feed_writer.events) == 1
        event_title = connection.execute("SELECT title FROM event_tracking_events").fetchone()[0]
        assert event_title == "GIWA fake bridge security incident"
        assert tracker.discover_official_accounts() == {"discovered": 1, "failed": 0, "bound": 1}

        handles = [row["handle_lower"] for row in connection.execute("SELECT handle_lower FROM event_tracking_accounts")]
        assert handles == ["giwaofficial"]
        assert connection.execute("SELECT COUNT(*) FROM event_tracking_bindings").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM hottopic_inbox").fetchone()[0] == 0

        def scanner(_account, _cutoff):
            return [_official_update(clock)], None, None

        assert tracker.poll_due_accounts(scanner) == {"polled": 1, "accepted": 1, "errors": 0}
        assert tracker.classify_official_updates() == {"classified": 1, "material": 1, "failed": 0}
        dispatched = tracker.dispatch_publications()
        assert dispatched["submitted"] == 1
        assert dispatcher.submitted == [(41, "official-progress")]
        assert dispatcher.created[0]["post"]["tweet_id"] == "official-progress"
        assert connection.execute("SELECT COUNT(*) FROM hottopic_inbox").fetchone()[0] == 0

        dispatcher.statuses[41] = "duplicate"
        assert tracker.refresh_publication_statuses() == {"duplicate": 1, "published": 0}
        assert connection.execute("SELECT status FROM event_tracking_publication_outbox").fetchone()[0] == "duplicate"

        clock.advance(hours=25)
        assert tracker.maintain() == {"ended": 1}
        event = connection.execute("SELECT status,end_reason FROM event_tracking_events").fetchone()
        assert dict(event) == {"status": "ended", "end_reason": "silence_24h"}
        assert connection.execute("SELECT status FROM event_tracking_bindings").fetchone()[0] == "released"
    finally:
        connection.close()


def test_account_candidates_do_not_require_citations_but_require_official_identity(tmp_path: Path) -> None:
    ai = FakeAI(include_citations=False, include_third_party=True)
    tracker, connection, clock, _dispatcher = _tracker(tmp_path, ai=ai)
    try:
        _seed_topic(connection, clock)
        tracker.observe_topics(["topic:giwa"])
        outcome = tracker.discover_official_accounts()

        assert outcome == {"discovered": 1, "failed": 0, "bound": 1}
        assert ai.web_search_calls == 1
        assert [row[0] for row in connection.execute("SELECT handle_lower FROM event_tracking_accounts ORDER BY handle_lower")] == ["giwaofficial"]
        assert connection.execute("SELECT COUNT(*) FROM event_tracking_bindings").fetchone()[0] == 1
        assert connection.execute("SELECT status FROM event_tracking_events").fetchone()[0] == "active"
        assert connection.execute("SELECT COUNT(*) FROM event_tracking_account_discoveries WHERE status='succeeded'").fetchone()[0] == 1
        discovery = connection.execute(
            "SELECT search_tool_calls_json,citations_json,result_json FROM event_tracking_account_discoveries"
        ).fetchone()
        assert json.loads(discovery[0])[0]["type"] == "web_search_call"
        assert json.loads(discovery[1]) == []
        assert [item["handle"] for item in json.loads(discovery[2])["accounts"]] == ["GIWAofficial"]
        assert connection.execute("SELECT 1 FROM event_tracking_accounts WHERE handle_lower='lookonchain'").fetchone() is None
    finally:
        connection.close()


def test_official_discovery_recovers_json_after_explanatory_prefix(tmp_path: Path) -> None:
    tracker, connection, clock, _dispatcher = _tracker(tmp_path, ai=FakeAI(prefix_discovery=True))
    try:
        _seed_topic(connection, clock)
        tracker.observe_topics(["topic:giwa"])

        assert tracker.discover_official_accounts() == {"discovered": 1, "failed": 0, "bound": 1}
        assert connection.execute("SELECT screen_name FROM event_tracking_accounts").fetchone()[0] == "GIWAofficial"
    finally:
        connection.close()


def test_discovery_failure_does_not_reopen_cycle_on_topic_refresh(tmp_path: Path) -> None:
    ai = FakeAI(fail_discovery=True)
    tracker, connection, clock, _dispatcher = _tracker(tmp_path, ai=ai)
    try:
        _seed_topic(connection, clock)
        tracker.observe_topics(["topic:giwa"])
        tracker.discover_official_accounts()

        with connection:
            connection.execute("UPDATE topics SET working_title=? WHERE topic_id=?", ("GIWA 事故处置更新", "topic:giwa"))
        clock.advance(minutes=1)
        assert tracker.observe_topics(["topic:giwa"])["tracked"] == 1
        assert connection.execute("SELECT COUNT(*) FROM event_tracking_cycles").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM event_tracking_account_discoveries").fetchone()[0] == 1
    finally:
        connection.close()


def test_distinct_topics_never_share_tracking_event_from_model_identity(tmp_path: Path) -> None:
    tracker, connection, clock, _dispatcher = _tracker(tmp_path)
    try:
        _seed_topic(connection, clock, "topic:first")
        _seed_topic(connection, clock, "topic:second")
        assert tracker.observe_topics(["topic:first", "topic:second"]) == {
            "assessed": 2, "tracked": 2, "failed": 0,
        }
        assert connection.execute("SELECT COUNT(*) FROM event_tracking_events").fetchone()[0] == 2
    finally:
        connection.close()


def test_topic_merge_retires_duplicate_tracking_cycle(tmp_path: Path) -> None:
    tracker, connection, clock, dispatcher = _tracker(tmp_path)
    try:
        _seed_topic(connection, clock, "topic:first")
        _seed_topic(connection, clock, "topic:second")
        tracker.observe_topics(["topic:first", "topic:second"])
        events = {row["topic_id"]: row["event_id"] for row in connection.execute("SELECT topic_id,event_id FROM event_tracking_topic_links")}
        with connection:
            connection.execute(
                "INSERT INTO topic_merges VALUES(?,?,?,?,?)",
                ("merge:1", "topic:second", "topic:first", "same incident", clock().isoformat()),
            )
            connection.execute("UPDATE topics SET matching_status='archived',visibility='hidden' WHERE topic_id='topic:second'")
        result = tracker.reconcile_topic_merges()
        assert result["retired"] == 1
        assert len(dispatcher.dismissed) == 1
        assert connection.execute("SELECT COUNT(*) FROM event_tracking_events WHERE status='discovering'").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM event_tracking_events WHERE end_reason='topic_merged'").fetchone()[0] == 1
        assert tracker.reconcile_topic_merges() == {"moved": 0, "retired": 0}
        assert set(events.values()) == {row["event_id"] for row in connection.execute("SELECT event_id FROM event_tracking_events")}
    finally:
        connection.close()


def test_legacy_multi_topic_event_is_not_propagated_by_merge_history(tmp_path: Path) -> None:
    tracker, connection, clock, dispatcher = _tracker(tmp_path)
    try:
        for topic_id in ("topic:first", "topic:second", "topic:unrelated"):
            _seed_topic(connection, clock, topic_id)
        tracker.observe_topics(["topic:first"])
        event_id = connection.execute("SELECT event_id FROM event_tracking_events").fetchone()[0]
        with connection:
            connection.execute(
                "INSERT INTO event_tracking_topic_links VALUES(?,?,?,?,?,?)",
                (event_id, "topic:unrelated", "old", "{}", clock().isoformat(), clock().isoformat()),
            )
            connection.execute(
                "INSERT INTO topic_merges VALUES(?,?,?,?,?)",
                ("merge:legacy", "topic:first", "topic:second", "same incident", clock().isoformat()),
            )
        assert tracker.reconcile_topic_merges() == {"moved": 0, "retired": 0}
        assert connection.execute("SELECT COUNT(*) FROM event_tracking_topic_links WHERE topic_id='topic:second'").fetchone()[0] == 0
        assert dispatcher.dismissed == []
    finally:
        connection.close()


def test_operator_tracking_starts_after_automatic_rejection_and_survives_rescan(tmp_path: Path) -> None:
    tracker, connection, clock, _dispatcher = _tracker(tmp_path)
    try:
        _seed_topic(connection, clock)
        snapshot = tracker._topic_snapshots(["topic:giwa"])[0]
        with connection:
            connection.execute(
                "INSERT INTO event_tracking_topic_assessments(topic_id,snapshot_hash,snapshot_json,decision,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?)",
                ("topic:giwa", snapshot["snapshot_hash"], json.dumps(snapshot), "do_not_track", clock().isoformat(), clock().isoformat()),
            )
        event_id = tracker.start_tracking_topic(
            "topic:giwa", actor="operator", reason="Follow the official response to the security incident",
            tracking_type="security_asset_incident", reader_value="asset_trading",
            confirmed_facts=["GIWA has acknowledged the bridge incident"],
            unconfirmed_claims=["Loss amount is not confirmed"],
            official_response_hypothesis={"entities": ["GIWA"], "why_likely": "Investigation is ongoing", "next_information": "Impact and remediation"},
        )
        assert tracker.start_tracking_topic(
            "topic:giwa", actor="operator", reason="Follow the official response to the security incident",
            tracking_type="security_asset_incident", reader_value="asset_trading",
            confirmed_facts=["GIWA has acknowledged the bridge incident"],
            unconfirmed_claims=["Loss amount is not confirmed"],
            official_response_hypothesis={"entities": ["GIWA"], "why_likely": "Investigation is ongoing", "next_information": "Impact and remediation"},
        ) == event_id
        with connection:
            connection.execute("UPDATE topics SET working_title='GIWA bridge investigation continues' WHERE topic_id='topic:giwa'")
        assert tracker.observe_topics(["topic:giwa"])["assessed"] == 0
        assert connection.execute("SELECT status FROM event_tracking_events WHERE event_id=?", (event_id,)).fetchone()[0] == "discovering"
        assert connection.execute("SELECT actual_model FROM event_tracking_topic_assessments WHERE topic_id='topic:giwa'").fetchone()[0] == "operator_override"
        assert tracker.discover_official_accounts(event_id=event_id)["bound"] == 1
    finally:
        connection.close()


def test_unchanged_topic_observation_releases_its_write_transaction(tmp_path: Path) -> None:
    tracker, connection, clock, _dispatcher = _tracker(tmp_path)
    probe = sqlite3.connect(tmp_path / "hottopic.sqlite", timeout=0.05)
    try:
        _seed_topic(connection, clock)
        assert tracker.observe_topics(["topic:giwa"]) == {"assessed": 1, "tracked": 1, "failed": 0}

        assert tracker.observe_topics(["topic:giwa"]) == {"assessed": 0, "tracked": 0, "failed": 0}
        assert connection.in_transaction is False
        assert tracker.observe_topics(["topic:giwa"]) == {"assessed": 0, "tracked": 0, "failed": 0}
        assert connection.in_transaction is False

        probe.execute("INSERT INTO hottopic_inbox(tweet_id) VALUES('concurrent-probe')")
        probe.commit()
        assert probe.execute("SELECT COUNT(*) FROM hottopic_inbox WHERE tweet_id='concurrent-probe'").fetchone()[0] == 1
    finally:
        probe.close()
        connection.close()


def test_unchanged_observation_leaves_web_search_boundary_writable(tmp_path: Path) -> None:
    tracker, connection, clock, _dispatcher = _tracker(tmp_path)
    probe = sqlite3.connect(tmp_path / "hottopic.sqlite", timeout=0.05)
    original_search = tracker.ai.web_search_json

    def search_with_concurrent_write(*, model: str, prompt: str):
        assert connection.in_transaction is False
        probe.execute("INSERT INTO hottopic_inbox(tweet_id) VALUES('during-search')")
        probe.commit()
        return original_search(model=model, prompt=prompt)

    tracker.ai.web_search_json = search_with_concurrent_write  # type: ignore[method-assign]
    try:
        _seed_topic(connection, clock)
        tracker.observe_topics(["topic:giwa"])
        tracker.observe_topics(["topic:giwa"])

        result = tracker.discover_official_accounts()

        assert result == {"discovered": 1, "failed": 0, "bound": 1}
        assert connection.execute("SELECT status FROM event_tracking_events").fetchone()[0] == "active"
        assert probe.execute("SELECT COUNT(*) FROM hottopic_inbox WHERE tweet_id='during-search'").fetchone()[0] == 1
    finally:
        probe.close()
        connection.close()


def test_observation_result_helper_preserves_callers_transaction(tmp_path: Path) -> None:
    tracker, connection, clock, _dispatcher = _tracker(tmp_path)
    try:
        _seed_topic(connection, clock)
        tracker.observe_topics(["topic:giwa"])
        connection.execute("BEGIN")
        connection.execute("INSERT INTO hottopic_inbox(tweet_id) VALUES('caller-owned')")

        tracker._save_topic_observation_result("topic:giwa", "track", clock().isoformat())

        assert connection.in_transaction is True
        connection.rollback()
        assert connection.execute("SELECT COUNT(*) FROM hottopic_inbox WHERE tweet_id='caller-owned'").fetchone()[0] == 0
    finally:
        connection.close()


def test_observe_topics_rejects_an_active_caller_transaction(tmp_path: Path) -> None:
    tracker, connection, clock, _dispatcher = _tracker(tmp_path)
    try:
        _seed_topic(connection, clock)
        connection.execute("BEGIN")
        connection.execute("INSERT INTO hottopic_inbox(tweet_id) VALUES('caller-owned')")

        try:
            tracker.observe_topics(["topic:giwa"])
        except RuntimeError as exc:
            assert "requires transaction ownership" in str(exc)
        else:
            raise AssertionError("observe_topics must not commit or cross an external call with a caller transaction")

        assert connection.in_transaction is True
        connection.rollback()
        assert connection.execute("SELECT COUNT(*) FROM hottopic_inbox WHERE tweet_id='caller-owned'").fetchone()[0] == 0
    finally:
        connection.close()


def test_openai_web_search_adapter_exposes_tool_calls_and_missing_citations(monkeypatch) -> None:
    requests: list[dict[str, Any]] = []

    class Response:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "model": "gpt-web",
                "usage": {"input_tokens": 20, "output_tokens": 8, "total_tokens": 28},
                "output": [
                    {"type": "web_search_call", "id": "ws_1", "action": {"type": "search", "query": "GIWA official X"}},
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "{\"accounts\":[]}",
                                "annotations": [{"type": "url_citation", "url": "https://giwa.example/official-x"}],
                            }
                        ],
                    },
                ],
            }

    def post(_url: str, **kwargs: Any) -> Response:
        requests.append(kwargs["json"])
        return Response()

    monkeypatch.setattr("packages.hottopic.event_tracking.requests.post", post)
    client = OpenAIEventTrackingAI(api_key="test", base_url="https://api.openai.com/v1", timeout_seconds=1)
    result = client.web_search_json(model="gpt-web", prompt="find official account")

    assert requests[0]["tools"] == [{"type": "web_search"}]
    assert requests[0]["include"] == ["web_search_call.action.sources"]
    assert result.tool_calls[0]["type"] == "web_search_call"
    assert result.citations == ["https://giwa.example/official-x"]

    class NoCitationResponse(Response):
        def json(self) -> dict[str, Any]:
            payload = super().json()
            payload["output"][1]["content"][0]["annotations"] = []
            return payload

    monkeypatch.setattr("packages.hottopic.event_tracking.requests.post", lambda *_args, **_kwargs: NoCitationResponse())
    result = client.web_search_json(model="gpt-web", prompt="find official account")
    assert result.tool_calls[0]["type"] == "web_search_call"
    assert result.citations == []


def test_openai_web_search_rejects_missing_tool_call(monkeypatch) -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "model": "gemini-3.1-flash-lite",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "{\"accounts\":[]}"}]}],
            }

    monkeypatch.setattr("packages.hottopic.event_tracking.requests.post", lambda *_args, **_kwargs: FakeResponse())
    client = OpenAIEventTrackingAI(api_key="test", base_url="https://ai.api.tm/v1", timeout_seconds=1)
    try:
        client.web_search_json(model="gemini-3.1-flash-lite", prompt="find official account")
    except ValueError as exc:
        assert "web_search_call" in str(exc)
    else:
        raise AssertionError("web_search_json must reject responses without web_search_call")


def test_event_tracking_split_clients_from_environment(monkeypatch) -> None:
    for name in (
        "HOTTOPIC_EVENT_WEB_SEARCH_OPENAI_API_KEY",
        "HOTTOPIC_EVENT_WEB_SEARCH_OPENAI_BASE_URL",
        "HOTTOPIC_EVENT_OPENAI_API_KEY",
        "HOTTOPIC_EVENT_OPENAI_BASE_URL",
        "HOTTOPIC_EVENT_TEXT_OPENAI_API_KEY",
        "HOTTOPIC_EVENT_TEXT_OPENAI_BASE_URL",
        "HOTTOPIC_EVENT_TEXT_API_STYLE",
        "ODAILY_LLM_API_KEY",
        "ODAILY_LLM_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOTTOPIC_OPENAI_API_KEY", "gemini-key")
    monkeypatch.setenv("HOTTOPIC_OPENAI_BASE_URL", "https://ai.api.tm/v1")

    # Discovery client must not fall back to the Gemini HOTTOPIC_OPENAI_* key.
    assert OpenAIEventTrackingAI.from_environment() is None

    text_client = OpenAIEventTrackingAI.from_text_environment()
    assert text_client is not None
    assert text_client.api_key == "gemini-key"
    assert text_client.base_url == "https://ai.api.tm/v1"
    assert text_client.api_style == "chat_completions"

    monkeypatch.setenv("HOTTOPIC_EVENT_WEB_SEARCH_OPENAI_API_KEY", "gpt-key")
    monkeypatch.setenv("HOTTOPIC_EVENT_WEB_SEARCH_OPENAI_BASE_URL", "https://ai.api.tm/v1")
    discovery_client = OpenAIEventTrackingAI.from_environment()
    assert discovery_client is not None
    assert discovery_client.api_key == "gpt-key"
    assert discovery_client.api_style == "responses"

    captured: list[tuple[str, dict[str, Any]]] = []

    class ChatResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "model": "gemini-3.1-flash-lite",
                "choices": [{"message": {"content": "[{\"topic_id\":\"t1\",\"decision\":\"do_not_track\"}]"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }

    def post(url: str, **kwargs: Any) -> ChatResponse:
        captured.append((url, kwargs["json"]))
        return ChatResponse()

    monkeypatch.setattr("packages.hottopic.event_tracking.requests.post", post)
    result = text_client.generate_json(model="gemini-3.1-flash-lite", prompt="judge")
    assert captured[0][0] == "https://ai.api.tm/v1/chat/completions"
    assert captured[0][1]["model"] == "gemini-3.1-flash-lite"
    assert "do_not_track" in result.text
    assert result.usage["total_tokens"] == 15

    try:
        text_client.web_search_json(model="gemini-3.1-flash-lite", prompt="search")
    except ValueError as exc:
        assert "responses" in str(exc)
    else:
        raise AssertionError("chat_completions client must refuse web_search_json")


def test_event_tracker_isolates_discovery_and_text_clients_and_retries_same_model(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOTTOPIC_EVENT_WEB_SEARCH_MODEL", "gpt-6.1-terra")
    monkeypatch.setenv("HOTTOPIC_EVENT_WEB_SEARCH_RETRY_MODEL", "gpt-6.1-terra")

    class TextOnlyAI:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def generate_json(self, *, model: str, prompt: str) -> EventModelResult:
            self.calls.append(model)
            return EventModelResult('[{"topic_id":"t1","decision":"do_not_track","tracking_type":"none","reader_value":"none","event_identity":"","confirmed_facts":[],"unconfirmed_claims":[],"reason":"no","official_response_hypothesis":null,"recommended_initial_window_hours":0,"stop_conditions":[],"confidence":0.1}]', model, {}, 1.0, {}, [], [])

        def web_search_json(self, *, model: str, prompt: str) -> EventModelResult:
            raise AssertionError("text_ai must never be called for web_search")

    class DiscoveryOnlyAI:
        def __init__(self) -> None:
            self.search_calls: list[str] = []

        def generate_json(self, *, model: str, prompt: str) -> EventModelResult:
            raise AssertionError("discovery_ai must never be called for text generation")

        def web_search_json(self, *, model: str, prompt: str) -> EventModelResult:
            self.search_calls.append(model)
            if len(self.search_calls) == 1:
                raise RuntimeError("transient TLS EOF")
            return EventModelResult('{"accounts":[],"reason":"none"}', model, {}, 1.0, {}, [], [{"type": "web_search_call"}])

    connection = sqlite3.connect(tmp_path / "hottopic.sqlite")
    connection.row_factory = sqlite3.Row
    text_ai = TextOnlyAI()
    discovery_ai = DiscoveryOnlyAI()
    tracker = EventTracker(
        connection,
        primary_database_path=tmp_path / "primary.sqlite",
        discovery_ai=discovery_ai,
        text_ai=text_ai,
        enabled=True,
        owns_connection=True,
    )
    try:
        assert tracker._discovery_model_attempts() == ("gpt-6.1-terra", "gpt-6.1-terra")
        assert tracker.topic_model == "gemini-3.1-flash-lite"
        assert tracker.topic_fallback_model == "gemini-3-flash"
        assert tracker.discovery_model == "gpt-6.1-terra"
        result = tracker._call_text(prompt="judge", models=(tracker.topic_model, tracker.topic_fallback_model))
        assert result.model == "gemini-3.1-flash-lite"
        assert text_ai.calls == ["gemini-3.1-flash-lite"]
        assert discovery_ai.search_calls == []

        with connection:
            connection.execute(
                """
                INSERT INTO event_tracking_events(
                  event_id,identity_key,identity_tokens_json,title,tracking_type,reader_value,status,rationale,
                  confirmed_facts_json,unconfirmed_claims_json,official_response_hypothesis_json,created_at,updated_at
                ) VALUES('ev1','k1','[]','test','security_asset_incident','asset_trading','discovering','r','[]','[]','{}','2026-12-23T00:00:00+00:00','2026-12-23T00:00:00+00:00')
                """
            )
            connection.execute(
                """
                INSERT INTO event_tracking_cycles(
                  cycle_id,event_id,status,started_at,initial_expires_at,expires_at,hard_expires_at,created_at,updated_at
                ) VALUES('cy1','ev1','discovering','2026-12-23T00:00:00+00:00','2026-12-26T00:00:00+00:00','2026-12-26T00:00:00+00:00','2026-12-30T00:00:00+00:00','2026-12-23T00:00:00+00:00','2026-12-23T00:00:00+00:00')
                """
            )
        row = connection.execute(
            """
            SELECT c.*,e.title,e.tracking_type,e.reader_value,e.rationale,e.confirmed_facts_json,
                   e.unconfirmed_claims_json,e.official_response_hypothesis_json
            FROM event_tracking_cycles c JOIN event_tracking_events e ON e.event_id=c.event_id
            WHERE c.cycle_id='cy1'
            """
        ).fetchone()
        outcome = tracker._discover_cycle(dict(row))
        assert outcome == {"status": "no_official_account", "bound": 0}
        assert discovery_ai.search_calls == ["gpt-6.1-terra", "gpt-6.1-terra"]
    finally:
        tracker.close()
