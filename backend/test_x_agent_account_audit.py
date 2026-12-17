from __future__ import annotations

import json
from datetime import timedelta
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

from packages.editor_plugin_api import AuthenticatedEditor, EditorPluginApiServer
from packages.hottopic.service import HotTopicService, iso, utc_now
from packages.x_agent.account_audit import (
    ACCOUNT_AUDIT_MIN_CONTENT_COUNT,
    XAgentAccountAuditor,
    extract_raw_samples_from_sources,
    subscription_patch_from_audit,
)


def _insert_inbox_post(
    service: HotTopicService,
    handle: str,
    tweet_id: str,
    text: str,
    *,
    days_ago: int = 1,
    activity_type: str = "original",
    quote_text: str = "",
) -> None:
    created = utc_now() - timedelta(days=days_ago)
    payload = {
        "account_screen_name": handle,
        "account_name": handle,
        "tweet_id": tweet_id,
        "activity_type": activity_type,
        "author_screen_name": handle,
        "author_name": handle,
        "created_at": created.strftime("%a %b %d %H:%M:%S +0000 %Y"),
        "created_at_iso": iso(created),
        "url": f"https://x.com/{handle}/status/{tweet_id}",
        "text": text,
        "expanded_text": f"{text}\n引用: {quote_text}" if quote_text else text,
        "quote_id": f"q-{tweet_id}" if quote_text else None,
        "quote_author_screen_name": "other" if quote_text else None,
        "quote_text": quote_text or None,
        "reply_to": None,
        "replies": 0,
        "reposts": 0,
        "quotes": 0,
        "likes": 0,
        "views": 0,
    }
    with service.db:
        service.db.execute(
            "INSERT OR IGNORE INTO hottopic_inbox(tweet_id,screen_name_lower,payload_json,collected_at,processed_at) "
            "VALUES(?,?,?,?,?)",
            (tweet_id, handle.lower(), json.dumps(payload, ensure_ascii=False), iso(created), iso(created)),
        )


def test_auditor_normalizes_partial_and_switch_recommendations() -> None:
    def post_json(_base: str, _key: str, body: bytes, _timeout: float) -> dict:
        payload = json.loads(body.decode("utf-8"))
        assert payload.get("reasoning_effort") == "none"
        assert "thinking" not in payload
        content = payload["messages"][0]["content"]
        if "0xMrDQ" in content:
            verdict = {
                "style_label": "Meme口水/梗图转发",
                "reason": "长期发 Meme 口号与简短引用，缺乏热点议题和边际新闻。",
                "module_actions": {
                    "hot_topic": "disable",
                    "investment_leads": "disable",
                    "project_promotion": "disable",  # already off -> should normalize to keep
                    "market_sentiment": "keep",
                },
                "evidence_tweet_ids": ["t-1", "t-2"],
            }
        else:
            verdict = {
                "style_label": "具体项目/撸毛按头",
                "reason": "很少讨论大事，但持续输出具体项目积分与撸毛路径，适合按头操作。",
                "module_actions": {
                    "hot_topic": "disable",
                    "investment_leads": "disable",
                    "project_promotion": "enable",
                    "market_sentiment": "keep",
                },
                "evidence_tweet_ids": ["x-1"],
            }
        return {"choices": [{"message": {"content": json.dumps(verdict, ensure_ascii=False)}}]}

    auditor = XAgentAccountAuditor(
        base_url="http://127.0.0.1:4000/v1",
        api_key="test-key",
        post_json=post_json,
    )
    switches = {
        "hot_topic_enabled": True,
        "investment_leads_enabled": True,
        "project_promotion_enabled": False,
        "market_sentiment_enabled": False,
    }
    drop_verdict = auditor.audit(
        {"screen_name": "0xMrDQ", "current_switches": switches, "stats": {}},
        [
            {"tweetId": "t-1", "createdAt": "2026-12-01T00:00:00+00:00", "activityType": "original", "authorText": "NAIWA to the moon", "quotedText": "", "url": "https://x.com/0xMrDQ/status/t-1"},
            {"tweetId": "t-2", "createdAt": "2026-12-02T00:00:00+00:00", "activityType": "quote", "authorText": "Good take.", "quotedText": "macro", "url": "https://x.com/0xMrDQ/status/t-2"},
        ],
    )
    assert drop_verdict.recommendation == "disable_modules"
    assert drop_verdict.module_recommendations == {
        "hot_topic": "disable",
        "investment_leads": "disable",
        "project_promotion": "keep",
        "market_sentiment": "keep",
    }
    assert subscription_patch_from_audit(switches, drop_verdict.module_recommendations) == {
        "hot_topic_enabled": False,
        "investment_leads_enabled": False,
    }

    switch_verdict = auditor.audit(
        {"screen_name": "0xXiaoji", "current_switches": switches, "stats": {}},
        [
            {"tweetId": "x-1", "createdAt": "2026-12-07T00:00:00+00:00", "activityType": "original", "authorText": "Form 扭蛋 20u成本撸48u", "quotedText": "", "url": "https://x.com/0xXiaoji/status/x-1"},
        ],
    )
    assert switch_verdict.recommendation == "switch_modules"
    assert subscription_patch_from_audit(switches, switch_verdict.module_recommendations) == {
        "hot_topic_enabled": False,
        "investment_leads_enabled": False,
        "project_promotion_enabled": True,
    }


def test_extract_raw_samples_combines_sources_without_30d_cutoff() -> None:
    samples = extract_raw_samples_from_sources(
        inbox_rows=[{
            "tweet_id": "10",
            "collected_at": "2026-09-28T00:00:00+00:00",
            "payload_json": json.dumps({
                "tweet_id": "10",
                "activity_type": "quote",
                "text": "Good take.",
                "quote_text": "Quoted text",
                "created_at_iso": "2026-09-28T00:00:00+00:00",
                "url": "https://x.com/a/status/10",
            }),
        }],
        content_rows=[{
            "tweet_id": "11",
            "activity_type": "original",
            "content_text": "Older post outside 30d window",
            "expanded_text": "Older post outside 30d window",
            "created_at": "2026-10-01T00:00:00+00:00",
            "source_url": "https://x.com/a/status/11",
            "references_json": "{}",
        }],
        material_rows=[
            {
                "material_id": "10",  # duplicate of inbox -> lower priority, ignored
                "relation": "quote",
                "last_observed_at": "2026-09-28T00:00:00+00:00",
                "payload_json": json.dumps({"material_id": "10", "text": "shorter", "url": ""}),
            },
            {
                "material_id": "12",
                "relation": "repost",
                "activity_at": "2026-12-08T00:00:00+00:00",
                "payload_json": json.dumps({
                    "material_id": "12",
                    "author_screen_name": "origin",
                    "text": "Pure repost body",
                    "url": "https://x.com/origin/status/12",
                }),
            },
        ],
        limit=20,
    )
    assert [item["tweetId"] for item in samples] == ["12", "11", "10"]
    assert samples[0]["authorText"].startswith("[纯转发 @origin]")
    assert samples[2]["authorText"] == "Good take."
    assert samples[2]["quotedText"] == "Quoted text"


def test_ratio_review_threshold_tiebreaker_audit_and_human_decisions(tmp_path: Path) -> None:
    service = HotTopicService(tmp_path / "hottopic.sqlite", workers=1)
    try:
        for handle in ("low_new", "noise_heavy", "noise_light", "lead_winner", "promo_switcher", "sparse_posts"):
            service.add_x_agent_account(handle)

        with service.db:
            # Below minimum threshold (< 10): excluded from bottom decile & low-efficiency pool
            service.db.execute(
                "UPDATE hottopic_accounts SET cumulative_content_count=5,cumulative_hot_topic_count=0 WHERE screen_name_lower='low_new'"
            )
            # Zero-topic heavy poster (500 posts, 0 topics) -> must sort BEFORE noise_light (25 posts, 0 topics)
            service.db.execute(
                "UPDATE hottopic_accounts SET cumulative_content_count=500,cumulative_hot_topic_count=0 WHERE screen_name_lower='noise_heavy'"
            )
            service.db.execute(
                "UPDATE hottopic_accounts SET cumulative_content_count=25,cumulative_hot_topic_count=0 WHERE screen_name_lower='noise_light'"
            )
            service.db.execute(
                "UPDATE hottopic_accounts SET cumulative_content_count=200,cumulative_hot_topic_count=0 WHERE screen_name_lower='promo_switcher'"
            )
            service.db.execute(
                "UPDATE hottopic_accounts SET cumulative_content_count=120,cumulative_hot_topic_count=0 WHERE screen_name_lower='lead_winner'"
            )
            service.db.execute(
                "UPDATE hottopic_accounts SET cumulative_content_count=12,cumulative_hot_topic_count=0 WHERE screen_name_lower='sparse_posts'"
            )
            service.db.execute(
                "UPDATE hottopic_accounts SET market_sentiment_enabled=1 "
                "WHERE screen_name_lower IN ('noise_heavy','noise_light','promo_switcher','sparse_posts')"
            )
            # Historical lead attribution remains available outside the recommendation pool.
            now = iso(utc_now())
            service.db.execute(
                "INSERT INTO investment_lead_materials(material_id,content_hash,relation,payload_json,first_observed_at,last_observed_at,completeness) "
                "VALUES('m-win','h-win','original','{}',?,?,'complete')",
                (now, now),
            )
            service.db.execute(
                "INSERT INTO investment_lead_observations(material_id,content_hash,screen_name_lower,relation,first_observed_at,last_observed_at) "
                "VALUES('m-win','h-win','lead_winner','original',?,?)",
                (now, now),
            )
            service.db.execute(
                "INSERT INTO investment_leads(id,subject,driver_logic,first_seen_at,last_substantive_at,created_at,updated_at) "
                "VALUES('lead-1','NVDA','Earnings catalyst',?,?,?,?)",
                (now, now, now, now),
            )
            service.db.execute(
                "INSERT INTO investment_lead_sources(lead_id,material_id,content_hash,role,created_at) "
                "VALUES('lead-1','m-win','h-win','primary',?)",
                (now,),
            )

        for idx in range(8):
            _insert_inbox_post(service, "noise_heavy", f"nh-{idx}", f"Meme pump #{idx}", days_ago=40 + idx)
            _insert_inbox_post(service, "noise_light", f"nl-{idx}", f"Only meme #{idx}", days_ago=idx)
            _insert_inbox_post(service, "promo_switcher", f"ps-{idx}", f"Form airdrop route #{idx}", days_ago=idx)
        for idx in range(2):
            _insert_inbox_post(service, "sparse_posts", f"sp-{idx}", f"Short post #{idx}", days_ago=idx)

        bottom = service.list_x_agent_accounts(hot_topic_ratio_review=True, review_scope="bottom_decile")
        assert bottom["hotTopicRatioReviewCohortCount"] == 5  # low_new excluded (<10)
        assert bottom["items"][0]["screenName"] == "noise_heavy"  # 0/500 floats to the top

        pool = service.list_x_agent_accounts(hot_topic_ratio_review=True, review_scope="low_efficiency_pool")
        assert [item["screenName"] for item in pool["items"]] == [
            "noise_heavy", "promo_switcher", "noise_light", "sparse_posts",
        ]
        assert pool["auditSummary"]["eligibleCount"] == 4
        assert ACCOUNT_AUDIT_MIN_CONTENT_COUNT == 10

        calls: list[str] = []

        def post_json(_base: str, _key: str, body: bytes, _timeout: float) -> dict:
            req = json.loads(body.decode("utf-8"))
            text = req["messages"][0]["content"]
            for name in ("noise_heavy", "noise_light", "promo_switcher"):
                if f'"{name}"' in text:
                    calls.append(name)
                    if name == "promo_switcher":
                        verdict = {
                            "style_label": "具体项目/按头操作",
                            "reason": "只发具体项目撸毛玩法，建议关热点与线索，改开按头操作。",
                            "module_actions": {
                                "hot_topic": "disable",
                                "investment_leads": "disable",
                                "project_promotion": "enable",
                                "market_sentiment": "keep",
                            },
                            "evidence_tweet_ids": ["ps-0"],
                        }
                    else:
                        verdict = {
                            "style_label": "Meme口水",
                            "reason": "持续发 Meme 口水话，建议关闭热点和投资线索。",
                            "module_actions": {
                                "hot_topic": "disable",
                                "investment_leads": "disable",
                                "project_promotion": "keep",
                                "market_sentiment": "keep",
                            },
                            "evidence_tweet_ids": [],
                        }
                    return {"choices": [{"message": {"content": json.dumps(verdict, ensure_ascii=False)}}]}
            raise AssertionError("unexpected account audited")

        auditor = XAgentAccountAuditor(base_url="http://127.0.0.1:4000/v1", api_key="k", post_json=post_json)
        run_result = service.run_account_audit_if_due(auditor=auditor)
        assert run_result is not None
        assert run_result["status"] == "succeeded"
        assert run_result["candidate_count"] == 4
        assert run_result["disable_count"] == 2
        assert run_result["switch_count"] == 1
        assert run_result["insufficient_count"] == 1
        assert set(calls) == {"noise_heavy", "noise_light", "promo_switcher"}  # sparse_posts skipped LLM (<5)

        # AI audit MUST NOT automatically change any subscription switches.
        before = service.list_x_agent_accounts(query="promo_switcher")["items"][0]
        assert before["hotTopicEnabled"] is True
        assert before["investmentLeadsEnabled"] is True
        assert before["projectPromotionEnabled"] is False
        assert before["audit"]["recommendation"] == "switch_modules"
        assert before["audit"]["humanDecision"] == "pending"

        # Within 7 days, scheduled run does not repeat automatically.
        assert service.run_account_audit_if_due(auditor=auditor) is None

        # Dismiss noise_light (keeps switches untouched) and verify 30d cooldown preserves dismiss.
        dismissed = service.decide_account_audit(screen_name="noise_light", action="dismiss", actor="op@example.com")
        assert dismissed["hotTopicEnabled"] is True
        assert dismissed["audit"]["humanDecision"] == "dismissed"

        # Apply promo_switcher recommendation -> disables hot_topic & investment_leads, enables project_promotion.
        applied = service.decide_account_audit(screen_name="promo_switcher", action="apply", actor="op@example.com")
        assert applied["hotTopicEnabled"] is False
        assert applied["investmentLeadsEnabled"] is False
        assert applied["projectPromotionEnabled"] is True
        assert applied["audit"]["humanDecision"] == "applied"

        # Manually queued run skips already-audited-within-7d & dismissed accounts unless force=True.
        service.queue_account_audit_run(trigger_kind="manual", force=False, requested_by="op@example.com")
        manual_res = service.run_account_audit_if_due(auditor=auditor)
        assert manual_res is not None
        assert manual_res["candidate_count"] == 0
    finally:
        service.close()


def test_account_audit_console_routes(tmp_path: Path) -> None:
    hottopic = HotTopicService(tmp_path / "routes.sqlite", workers=1)
    hottopic.add_x_agent_account("alpha")
    with hottopic.db:
        hottopic.db.execute(
            "UPDATE hottopic_accounts SET cumulative_content_count=30,cumulative_hot_topic_count=0,"
            "market_sentiment_enabled=1 WHERE screen_name_lower='alpha'"
        )
    for idx in range(6):
        _insert_inbox_post(hottopic, "alpha", f"a-{idx}", f"Meme fluff {idx}")

    def post_json(_base: str, _key: str, _body: bytes, _timeout: float) -> dict:
        verdict = {
            "style_label": "Meme口水",
            "reason": "测试建议关闭。",
            "module_actions": {
                "hot_topic": "disable",
                "investment_leads": "disable",
                "project_promotion": "keep",
                "market_sentiment": "keep",
            },
            "evidence_tweet_ids": ["a-0"],
        }
        return {"choices": [{"message": {"content": json.dumps(verdict, ensure_ascii=False)}}]}

    hottopic.run_account_audit(
        trigger_kind="cli",
        auditor=XAgentAccountAuditor(base_url="http://127.0.0.1:4000/v1", api_key="k", post_json=post_json),
    )

    class FakeEditorService:
        api_settings = SimpleNamespace(cors_allow_origin="*")

        def __init__(self, ht: HotTopicService) -> None:
            self.hottopic = ht

        def authenticate_console_admin(self, _authorization: str | None) -> AuthenticatedEditor:
            return AuthenticatedEditor(user_id="op", email="op@example.com", display_name="op")

        def get_x_agent_accounts(self, actor: AuthenticatedEditor, payload: dict) -> dict:
            from packages.editor_plugin_api import EditorPluginNewsGenService

            return EditorPluginNewsGenService.get_x_agent_accounts(self, actor, payload)

        def run_x_agent_account_audit(self, actor: AuthenticatedEditor, payload: dict) -> dict:
            from packages.editor_plugin_api import EditorPluginNewsGenService

            return EditorPluginNewsGenService.run_x_agent_account_audit(self, actor, payload)

        def decide_x_agent_account_audit(self, actor: AuthenticatedEditor, payload: dict) -> dict:
            from packages.editor_plugin_api import EditorPluginNewsGenService

            return EditorPluginNewsGenService.decide_x_agent_account_audit(self, actor, payload)

    server = EditorPluginApiServer(("127.0.0.1", 0), FakeEditorService(hottopic))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = HTTPConnection(*server.server_address)
        conn.request(
            "POST",
            "/console/x-agent/accounts",
            json.dumps({"hot_topic_ratio_review": True, "review_scope": "low_efficiency_pool", "audit_filter": "disable_modules"}),
            {"Content-Type": "application/json", "Authorization": "Bearer fixture"},
        )
        res = json.loads(conn.getresponse().read())
        assert res["ok"] is True
        assert res["data"]["total"] == 1
        assert res["data"]["items"][0]["audit"]["recommendation"] == "disable_modules"
        conn.close()

        conn = HTTPConnection(*server.server_address)
        conn.request(
            "POST",
            "/console/x-agent/account-audits/run",
            json.dumps({"force": False}),
            {"Content-Type": "application/json", "Authorization": "Bearer fixture"},
        )
        queued = json.loads(conn.getresponse().read())
        assert queued["ok"] is True
        assert queued["data"]["run"]["status"] == "queued"
        conn.close()

        conn = HTTPConnection(*server.server_address)
        conn.request(
            "POST",
            "/console/x-agent/account-audits/decide",
            json.dumps({"screen_name": "alpha", "action": "apply"}),
            {"Content-Type": "application/json", "Authorization": "Bearer fixture"},
        )
        decided = json.loads(conn.getresponse().read())
        assert decided["ok"] is True
        assert decided["data"]["item"]["hotTopicEnabled"] is False
        assert decided["data"]["item"]["investmentLeadsEnabled"] is False
        assert decided["data"]["item"]["audit"]["humanDecision"] == "applied"
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        hottopic.close()


def test_scheduled_audit_cools_down_after_failure(tmp_path: Path) -> None:
    service = HotTopicService(tmp_path / "cooldown.sqlite", workers=1)
    try:
        service.add_x_agent_account("alpha")
        with service.db:
            service.db.execute(
                "UPDATE hottopic_accounts SET cumulative_content_count=20,cumulative_hot_topic_count=0,"
                "market_sentiment_enabled=1 WHERE screen_name_lower='alpha'"
            )
        for idx in range(6):
            _insert_inbox_post(service, "alpha", f"c-{idx}", f"Fluff {idx}")

        def failing_post(_b: str, _k: str, _body: bytes, _t: float) -> dict:
            raise RuntimeError("503 overloaded")

        failing = XAgentAccountAuditor(base_url="http://127.0.0.1:4000/v1", api_key="k", post_json=failing_post)
        first = service.run_account_audit_if_due(auditor=failing)
        assert first is not None
        assert first["status"] == "failed"
        # Immediate next poll must respect the 1-hour scheduled retry cooldown.
        assert service.run_account_audit_if_due(auditor=failing) is None
    finally:
        service.close()


def test_auditor_disables_thinking_for_deepseek_flash() -> None:
    seen: list[dict] = []

    def post_json(_base: str, _key: str, body: bytes, _timeout: float) -> dict:
        payload = json.loads(body.decode("utf-8"))
        seen.append(payload)
        return {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "style_label": "Meme口水",
                        "reason": "只发Meme废话",
                        "module_actions": {
                            "hot_topic": "disable",
                            "investment_leads": "disable",
                            "project_promotion": "keep",
                            "market_sentiment": "keep",
                        },
                        "evidence_tweet_ids": ["t-1"],
                    }, ensure_ascii=False)
                }
            }]
        }

    auditor = XAgentAccountAuditor(
        primary_model="deepseek-flash",
        fallback_model="deepseek-flash",
        base_url="https://api.deepseek.com/v1",
        api_key="test-ds-key",
        post_json=post_json,
    )
    verdict = auditor.audit(
        {
            "screen_name": "0xMrDQ",
            "current_switches": {
                "hot_topic_enabled": True,
                "investment_leads_enabled": True,
                "project_promotion_enabled": False,
                "market_sentiment_enabled": False,
            },
            "stats": {},
        },
        [{"tweetId": "t-1", "createdAt": "2026-12-01T00:00:00+00:00", "activityType": "original", "authorText": "NAIWA", "quotedText": "", "url": ""}],
    )
    assert verdict.recommendation == "disable_modules"
    assert seen[0]["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in seen[0]
