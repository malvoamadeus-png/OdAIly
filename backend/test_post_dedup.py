from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from packages.post_dedup import PostDedupRepository, keyword_matches, validate_comparisons, validate_keywords


def comparison(candidate_id: str, decision: str = "duplicate") -> dict:
    return {"candidate_id":candidate_id,"decision":decision,"source_point":"某协议被盗",
            "candidate_point":"某协议被盗","overlap":["同一被盗事件"],"new_facts":[],
            "independent_value":"无新增新闻点","reason":"相同事实"}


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


def test_published_pair_reuse_group_revision_and_online_only_delivery(monkeypatch):
    admin_dsn = os.getenv("ODAILY_TEST_POSTGRES_DSN")
    if not admin_dsn:
        pytest.skip("ODAILY_TEST_POSTGRES_DSN must point to an isolated test database")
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

        def insert(id: str, seconds: int, category: str | None, subject: str = "示例协议"):
            published = now-timedelta(minutes=8)+timedelta(seconds=seconds)
            with repo.connect() as conn:
                conn.execute("INSERT INTO odaily_reference_items(source_item_id,title,content,published_at) VALUES(%s,%s,%s,%s)",
                             (id,f"{subject}被盗标题{id}","同一次攻击",published))
                if category:
                    conn.execute("""INSERT INTO newsflash_production_metadata(delivery_key,origin_key,outlet_category,odaily_id,title,pushed_at,id_match_status)
                        VALUES(%s,'x',%s,%s,%s,%s,'matched')""", (f"delivery-{id}",category,id,f"{subject}被盗标题{id}",published))

        insert("1",0,"manual")
        insert("2",3,"ai_regular")
        insert("4",4,None)
        insert("5",5,"market")
        session = uuid4().hex
        assert repo.wechat_poll({"session_id":session,"ready":True}) == {"items":[]}
        repo.enqueue()
        job = repo.claim()
        assert job["source_id"] == "1"
        groups = [["示例协议","被盗"]]
        candidates = repo.candidates(job,groups)
        assert [row["id"] for row in candidates] == ["2"]
        repo.complete(job,groups,candidates,{"2":comparison("2")})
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
        candidates = repo.candidates(job,groups)
        assert set(repo.cached(job["source_id"],candidates)) == {"1"}
        repo.complete(job,groups,candidates,repo.cached(job["source_id"],candidates))
        assert repo.console("post_dedup_list",{},"editor")["total"] == 1

        insert("3",10,"ai_regular")
        repo.enqueue()
        third = repo.claim()
        candidates = repo.candidates(third,groups)
        assert {row["id"] for row in candidates} == {"1","2"}
        repo.complete(third,groups,candidates,{row["id"]:comparison(row["id"]) for row in candidates})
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
                cached.setdefault(row["id"],comparison(row["id"]))
            repo.complete(job,[["另一协议","被盗"]],candidates,cached)
        alerts = repo.console("post_dedup_list",{},"editor")["items"]
        assert len(alerts) == 3
        assert {member["id"] for member in alerts[0]["members"]} == {"6","7","8"}
    finally:
        from packages.common.pg_runtime import close_postgres_pools
        close_postgres_pools()
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s",(database_name,))
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(database_name)))
