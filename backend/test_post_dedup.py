from __future__ import annotations

import os
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from packages.post_dedup import (ELIGIBLE, PostDedupRepository, SourceOffline, article_online, check_articles, keyword_matches,
                                 online_candidates, require_source_online, review_batch, validate_comparisons, validate_keywords)


@pytest.mark.parametrize(("status", "html", "expected"), [
    (200, "<title>快讯标题 - Odaily</title>", True),
    (404, "", False), (410, "", False), (503, "", None), (302, "", None),
    (200, "<title>Odaily</title>", None), (200, "<title>Just a moment</title>", None),
])
def test_article_online_distinguishes_offline_and_inconclusive(monkeypatch, status, html, expected):
    from types import SimpleNamespace
    monkeypatch.setattr("packages.post_dedup.requests.get", lambda *a, **kw: SimpleNamespace(status_code=status, text=html))
    assert article_online("551603") is expected
    assert article_online("../other") is None


def test_online_gate_skips_offline_and_retries_unknown(monkeypatch):
    import requests
    def timeout(*args, **kwargs):
        raise requests.Timeout()
    monkeypatch.setattr("packages.post_dedup.requests.get", timeout)
    assert article_online("1") is None
    monkeypatch.setattr("packages.post_dedup.check_articles", lambda ids: {str(i): str(i) == "1" for i in ids})
    assert online_candidates([{"id":"1"}, {"id":"2"}]) == [{"id":"1"}]
    with pytest.raises(SourceOffline):
        require_source_online("2")
    monkeypatch.setattr("packages.post_dedup.check_articles", lambda ids: {str(i): None for i in ids})
    with pytest.raises(RuntimeError, match="无法确认"):
        require_source_online("1")


def test_timed_checks_return_unknown_without_waiting(monkeypatch):
    from threading import Event
    release = Event()
    monkeypatch.setattr("packages.post_dedup.article_online", lambda _: release.wait(2))
    try:
        assert check_articles(["1"], timeout=0.01) == {"1": None}
    finally:
        release.set()


def test_eligible_sql_placeholders_are_properly_escaped():
    # Ensure literal '%' in regexes is escaped as '%%' so psycopg accepts the two time-bound placeholders.
    rendered = ELIGIBLE % ("'2026-12-25T00:00:00Z'", "'2026-12-25T01:00:00Z'")
    assert "[0-9.]+%$'" in rendered


def comparison(candidate_id: str, decision: str = "duplicate") -> dict:
    return {"candidate_id":candidate_id,"decision":decision,"source_point":"某协议被盗",
            "candidate_point":"某协议被盗","overlap":["同一被盗事件"],"new_facts":[],
            "independent_value":"无新增新闻点","reason":"相同事实"}


def confirmed_comparison(candidate_id: str) -> dict:
    return {**comparison(candidate_id),"identity_confirmation":{"confirmed":True,"evidence_kind":"same_specific_report",
            "source_quote":"同一次攻击","candidate_quote":"同一次攻击"}}


def test_keyword_groups_and_strict_candidate_coverage():
    groups = validate_keywords({"groups":[["EXAMPLE","被盗"],["示例协议","攻击"]]})
    assert keyword_matches({"title":"Example 被盗", "content":""}, groups)
    assert keyword_matches({"title":"示例协议", "content":"遭受攻击"}, groups)
    assert not keyword_matches({"title":"Example 融资", "content":""}, groups)
    assert validate_comparisons({"comparisons":[comparison("1")]},{"1"})["1"]["decision"] == "duplicate"
    with pytest.raises(ValueError):
        validate_comparisons({"comparisons":[comparison("1")]},{"1","2"})
    with pytest.raises(ValueError):
        validate_comparisons({"comparisons":[comparison("1","merge")]},{"1"})


def test_later_vvv_transaction_is_not_part_of_earlier_daily_total():
    source = {"id":"later","title":"Arthur Hayes再次从Wintermute收到8256枚VVV，价值24.63万美元",
        "content":"据 Onchain Lens 监测，Arthur Hayes 从 Wintermute 收到额外 8256 枚 VVV，价值 24.63 万美元，其预计平均入场价升至 29.54 美元，此次买入价格较此前买入价高 44.6%。他当前持有 2.4806 万枚 VVV，价值 74.02 万美元。",
        "published_at":"2026-12-23T09:49:58+00:00"}
    earlier = {"id":"earlier","title":"Arthur Hayes今日买入48.6万美元VVV，12月8日起累计花费632.1万美元建仓山寨币",
        "content":"据链上分析师 Ai 姨监测，Arthur Hayes 今日买入 48.6 万美元 VVV，自 12 月 8 日起累计花费 632.1 万美元建仓山寨币。",
        "published_at":"2026-12-23T06:55:27+00:00"}
    mistaken = {**comparison("earlier","merge"),"source_point":"再次收到8256枚VVV","candidate_point":"今日累计买入48.6万美元VVV",
                "overlap":["当日总额包含后稿交易"],"new_facts":["后稿披露对手方"],"reason":"较早累计金额已覆盖后稿交易"}
    corrected = {**comparison("earlier","independent_progress"),"source_point":"再次收到8256枚VVV","candidate_point":"今日累计买入48.6万美元VVV",
                 "overlap":["同一账户同一币种"],"new_facts":["后稿收到额外8256枚VVV"],"independent_value":"后稿报告了新的交易动作",
                 "reason":"较早时点的累计数据并未明确覆盖后稿交易","source_quote":"收到额外 8256 枚 VVV","candidate_quote":"今日买入 48.6 万美元 VVV","evidence_kind":"none"}
    def generate(stage, _format, _prompt):
        return json.dumps({"comparisons":[mistaken if stage=="review" else corrected]},ensure_ascii=False)
    result = review_batch(source,[earlier],generate)
    assert result["earlier"]["decision"] == "independent_progress"
    assert result["earlier"]["initial_review"]["decision"] == "merge"


def test_same_trade_alert_requires_verifiable_confirmation():
    source = {"id":"source","title":"示例鲸鱼买入8256枚VVV","content":"交易哈希 abc123 显示买入8256枚VVV。",
              "published_at":"2026-12-23T10:00:00+00:00"}
    candidate = {"id":"candidate","title":"示例鲸鱼再次买入8256枚VVV","content":"交易哈希 abc123 显示买入8256枚VVV。",
                 "published_at":"2026-12-23T09:59:55+00:00"}
    def generate(stage, _format, _prompt):
        item = comparison("candidate")
        if stage=="identity_confirmation":
            item.update({"source_quote":"“交易哈希 abc123”","candidate_quote":"交易哈希 abc123",
                         "evidence_kind":"same_transaction_or_operation"})
        return json.dumps({"comparisons":[item]},ensure_ascii=False)
    assert review_batch(source,[candidate],generate)["candidate"]["decision"] == "duplicate"

    def invented_quote(stage, _format, _prompt):
        item=json.loads(generate(stage,_format,_prompt))["comparisons"][0]
        if stage=="identity_confirmation":
            item["candidate_quote"]="交易哈希从不存在"
        return json.dumps({"comparisons":[item]},ensure_ascii=False)
    assert review_batch(source,[candidate],invented_quote)["candidate"]["decision"] == "uncertain"

    attempts = 0
    def repair_quote(stage, fmt, prompt):
        nonlocal attempts
        if stage=="identity_confirmation":
            attempts += 1
            if attempts==1:
                return invented_quote(stage,fmt,prompt)
        return generate(stage,fmt,prompt)
    assert review_batch(source,[candidate],repair_quote)["candidate"]["decision"] == "duplicate"
    assert attempts==2


def test_published_pair_reuse_group_revision_and_online_only_delivery(monkeypatch):
    admin_dsn = os.getenv("ODAILY_TEST_POSTGRES_DSN")
    if not admin_dsn:
        pytest.skip("ODAILY_TEST_POSTGRES_DSN must point to an isolated test database")
    monkeypatch.setattr("packages.post_dedup.check_articles", lambda ids, **kwargs: {str(i): True for i in ids})
    database_name = f"odaily_post_dedup_{uuid4().hex[:12]}"
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))
    monkeypatch.setenv("ODAILY_STORAGE_BACKEND", "postgres")
    monkeypatch.setenv("ODAILY_POSTGRES_DSN", psycopg.conninfo.make_conninfo(admin_dsn, dbname=database_name))
    repo = PostDedupRepository()
    try:
        from packages.x_processing.repository import PostgresXProcessingRepository
        from packages.postgres_newsflash_operations import PostgresNewsflashOperationsRepository
        from packages.editor_plugin_postgres_local_store import PostgresEditorPluginLocalStore

        PostgresXProcessingRepository().init_schema()
        PostgresNewsflashOperationsRepository().init_schema(seed_defaults=False)
        repo.initialize()
        feed = PostgresEditorPluginLocalStore()
        now = datetime.now(UTC)
        with repo.connect() as conn:
            # The two reports were published just before activation and became due after it.
            conn.execute("INSERT INTO post_dedup_state(enabled_at) VALUES(%s)", (now-timedelta(minutes=7),))

        def insert(
            id: str,
            seconds: int,
            category: str | None,
            subject: str = "示例协议",
            *,
            title: str | None = None,
            content: str = "同一次攻击",
            meta_title: str | None = None,
            meta_matched: bool = True,
        ):
            published = now-timedelta(minutes=8)+timedelta(seconds=seconds)
            actual_title = title if title is not None else f"{subject}被盗标题{id}"
            with repo.connect() as conn:
                conn.execute("INSERT INTO odaily_reference_items(source_item_id,title,content,published_at) VALUES(%s,%s,%s,%s)",
                             (id,actual_title,content,published))
                if category:
                    conn.execute("""INSERT INTO newsflash_production_metadata(delivery_key,origin_key,outlet_category,odaily_id,title,pushed_at,id_match_status)
                        VALUES(%s,'x',%s,%s,%s,%s,%s)""",
                        (f"delivery-{id}",category,id if meta_matched else None,meta_title or actual_title,published,"matched" if meta_matched else "missing"))

        # Old unclassified item published before reverse-manual activation: should not backfill a job,
        # yet must still be recalled as a 72h candidate for newer jobs.
        with repo.connect() as conn:
            conn.execute("UPDATE post_dedup_state SET reverse_manual_enabled_at=%s", (now-timedelta(minutes=7),))
            conn.execute("INSERT INTO odaily_reference_items(source_item_id,title,content,published_at) VALUES(%s,%s,%s,%s)",
                         ("0","示例协议被盗标题0","同一次攻击",now-timedelta(hours=2)))

        insert("1",0,"manual")
        insert("2",3,"ai_regular")
        insert("4",4,None)
        insert("5",5,"market")
        insert("5b",5,"business",title="Gate事件市场“示例协议”被盗活动",meta_title="Gate 事件市场「示例协议」被盗活动",meta_matched=False)
        insert("5c",5,None,title="星球晚讯",content="1.示例协议被盗标题1；2.其他消息")
        insert("5d",5,None,title="ETH突破1600 USDT，24H涨幅2.02%",content="OKX 行情显示，ETH 突破 1600 USDT，示例协议被盗")
        insert("5e",5,None,title="Meme速递：示例协议被盗",content="示例协议被盗")
        insert("5f",5,None,title="CYPH 24小时上涨10.2%",content="示例协议被盗")
        session = uuid4().hex
        assert repo.wechat_poll({"session_id":session,"ready":True}) == {"items":[]}
        repo.enqueue()
        job = repo.claim()
        assert job["source_id"] == "1"
        groups = [["示例协议","被盗"]]
        candidates = repo.candidates(job,groups)
        assert [row["id"] for row in candidates] == ["0","2","4"]
        # Positive legacy decisions are not trusted until the identity confirmation runs.
        from psycopg.types.json import Jsonb
        with repo.connect() as conn:
            conn.execute("INSERT INTO post_dedup_pairs(left_id,right_id,decision,comparison) VALUES('1','2','duplicate',%s)", (Jsonb(comparison("2")),))
        assert repo.cached(job["source_id"],candidates)=={}
        repo.complete(job,groups,candidates,{"0":comparison("0","unrelated"),"2":confirmed_comparison("2"),"4":comparison("4","unrelated")})
        repo.publish_feed(feed)
        alerts = repo.console("post_dedup_list",{},"editor")
        assert alerts["total"] == 1
        first = alerts["items"][0]
        assert first["message"] == "请检查，“示例协议被盗标题1”、“示例协议被盗标题2”高度重复"
        message = repo.wechat_poll({"session_id":session,"ready":True})["items"][0]
        assert message["id"] == first["id"]
        assert repo.wechat_ack({"session_id":session,"id":first["id"],"ok":True})["acknowledged"]
        assert repo.wechat_poll({"session_id":uuid4().hex,"ready":True}) == {"items":[]}
        job = repo.claim()
        assert job["source_id"] == "2"
        candidates = repo.candidates(job,groups)
        assert set(repo.cached(job["source_id"],candidates)) == {"1"}
        repo.complete(job,groups,candidates,{**repo.cached(job["source_id"],candidates),"0":comparison("0","unrelated"),"4":comparison("4","unrelated")})
        # Reverse-excluded manual item "4" is actively enqueued and checked as manual.
        manual_job = repo.claim()
        assert manual_job["source_id"] == "4" and manual_job["category"] == "manual"
        repo.complete(manual_job,groups,[],{})
        assert repo.console("post_dedup_list",{},"editor")["total"] == 1

        insert("3",10,"ai_regular")
        repo.enqueue()
        third = repo.claim()
        candidates = repo.candidates(third,groups)
        assert {row["id"] for row in candidates} == {"0","1","2","4"}
        repo.complete(third,groups,candidates,{"0":comparison("0","unrelated"),"1":confirmed_comparison("1"),"2":confirmed_comparison("2"),"4":comparison("4","unrelated")})
        repo.publish_feed(feed)
        repo.publish_feed(feed)
        alerts = repo.console("post_dedup_list",{},"editor")["items"]
        assert len(alerts) == 2 and alerts[1]["superseded_by"] == alerts[0]["id"]
        assert {member["id"] for member in alerts[0]["members"]} == {"1","2","3"}
        assert len(feed.list_feed_items(limit=10,max_age_hours=1)) == 2
        assert repo.claim() is None
        repo.console("post_dedup_annotate",{"id":alerts[0]["id"],"accuracy":"correct","handling":"processed","note":"已处理"},"editor")
        assert repo.console("post_dedup_list",{},"editor")["items"][0]["note"] == "已处理"

        # All three reports are already present at the first five-minute check.
        for identifier, seconds in [("6", 20), ("7", 23), ("8", 25)]:
            insert(identifier,seconds,"ai_regular","另一协议")
        repo.enqueue()
        for identifier in ("6","7","8"):
            job = repo.claim()
            assert job["source_id"] == identifier
            candidates = repo.candidates(job,[["另一协议","被盗"]])
            assert len(candidates) == 2
            cached = repo.cached(identifier,candidates)
            for row in candidates:
                cached.setdefault(row["id"],confirmed_comparison(row["id"]))
            repo.complete(job,[["另一协议","被盗"]],candidates,cached)
        alerts = repo.console("post_dedup_list",{},"editor")["items"]
        assert len(alerts) == 3
        assert {member["id"] for member in alerts[0]["members"]} == {"6","7","8"}
        repo.publish_feed(feed)
        monkeypatch.setattr("packages.post_dedup.check_articles",
                            lambda ids, **kwargs: {str(i): str(i) != "8" for i in ids})
        repo.recheck_visible_alerts()
        with repo.connect() as conn:
            withdrawn = conn.execute("SELECT withdrawn_at,withdrawal_reason,wechat_state FROM post_dedup_alerts WHERE id=%s",
                                     (alerts[0]["id"],)).fetchone()
            assert withdrawn["withdrawn_at"] and "8" in withdrawn["withdrawal_reason"]
            assert withdrawn["wechat_state"] == "skipped"
            assert not conn.execute("SELECT 1 FROM editor_plugin_local_feed_items WHERE feed_item_id=%s",
                                    (f"post_dedup:{alerts[0]['id']}",)).fetchone()
    finally:
        from packages.common.pg_runtime import close_postgres_pools
        close_postgres_pools()
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s",(database_name,))
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(database_name)))
