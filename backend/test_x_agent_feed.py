from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from http.client import HTTPConnection
from threading import Thread

import psycopg
import pytest
from psycopg import sql

from packages.common.pg_runtime import close_postgres_pools
from packages.hottopic.postgres_schema import initialize_hottopic_schema
from packages.investment_leads.postgres_schema import initialize_investment_leads_schema
from packages.x_agent_feed.service import FeedServer, FeedStore


@pytest.fixture
def database(monkeypatch):
    admin_dsn = os.getenv("ODAILY_TEST_POSTGRES_DSN")
    if not admin_dsn:
        pytest.skip("ODAILY_TEST_POSTGRES_DSN must point to an isolated test database")
    name = f"x_agent_feed_test_{uuid.uuid4().hex[:16]}"
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    dsn = psycopg.conninfo.make_conninfo(admin_dsn, dbname=name)
    monkeypatch.setenv("ODAILY_POSTGRES_DSN", dsn)
    try:
        initialize_hottopic_schema()
        initialize_investment_leads_schema()
        yield dsn
    finally:
        close_postgres_pools()
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def save_lead(conn, lead_id, revision=1, replay=False, prompt_version='investment_leads_derive_v5'):
    if revision == 1:
        conn.execute("""
            INSERT INTO hottopic.investment_leads(id,subject,driver_logic,first_seen_at,last_substantive_at,created_at,updated_at,replay_json)
            VALUES(%s,'测试线索','测试逻辑',now(),now(),now(),now(),%s::jsonb)
        """, (lead_id, '{"label":"replay"}' if replay else '{}'))
    else:
        conn.execute("UPDATE hottopic.investment_leads SET revision=%s,last_substantive_at=now() WHERE id=%s", (revision, lead_id))
    conn.execute("""
        INSERT INTO hottopic.investment_lead_revisions(lead_id,revision,subject,driver_logic,conditions,assets_json,source_claims_json,source_materials_json,actual_model,prompt_version,created_at)
        VALUES(%s,%s,'测试线索','测试逻辑','','[]','[]','[]','fixture',%s,now())
    """, (lead_id, revision, prompt_version))


def save_call(conn, tweet_id):
    conn.execute("""
        INSERT INTO hottopic.x_agent_project_observations(identity_key,project_name,logic,logic_hash,operation_advice_json,account_lower,source_tweet_id,source_url,source_text,first_mentioned_at,last_mentioned_at,actual_model,created_at,updated_at)
        VALUES('name:p','测试项目','理由','hash','{"action":"测试","profit_source":"奖励"}','fixture',%s,'https://x.com/fixture/status/1','原帖',now(),now(),'fixture',now(),now())
        ON CONFLICT(identity_key,account_lower,logic_hash) DO UPDATE SET source_tweet_id=EXCLUDED.source_tweet_id,updated_at=now()
    """, (tweet_id,))


def test_committed_incremental_feed_bootstrap_and_retry(database):
    with psycopg.connect(database) as conn:
        save_lead(conn, "existing")
        save_lead(conn, "historical", replay=True)
        save_call(conn, "initial-call")
    store = FeedStore()
    store.initialize()
    store.initialize()
    initial = store.poll(None)
    assert {item["id"] for item in initial["items"]} == {"lead:existing", "call:1:initial-call"}
    cursor = int(initial["cursor"])
    assert store.poll(cursor)["items"] == []

    # The earlier writer is still uncommitted when a different worker finishes.
    with psycopg.connect(database) as first, psycopg.connect(database) as second:
        save_lead(first, "delayed")
        save_call(second, "next-call")
        second.commit()
        delivered = store.poll(cursor)
        assert [item["id"] for item in delivered["items"]] == ["call:1:next-call"]
        first.commit()
        delayed = store.poll(int(delivered["cursor"]))
        assert [item["id"] for item in delayed["items"]] == ["lead:delayed"]
        cursor = int(delayed["cursor"])
        save_call(second, "next-call")
        second.commit()
        save_lead(first, "existing", 2)
        first.commit()
        changed = store.poll(cursor)
        assert [(item["id"], item["revision"]) for item in changed["items"]] == [("lead:existing", 2)]
        first.execute("DELETE FROM hottopic.investment_leads WHERE id='existing'")
        first.commit()
    removed = store.poll(int(changed["cursor"]))
    assert removed["items"][0]["deleted"] is True
    assert removed["items"][0]["id"] == "lead:existing"
    assert store.sources("delayed") == []

    with psycopg.connect(database) as conn:
        save_lead(conn, "rolled-back")
        conn.rollback()
        conn.execute("""
            INSERT INTO hottopic.investment_lead_materials(material_id,content_hash,posted_at,relation,payload_json,first_observed_at,last_observed_at)
            VALUES('source-1','hash',now(),'original','{"author_screen_name":"fixture","url":"https://x.com/fixture/status/1","text":"来源测试"}',now(),now())
        """)
        conn.execute("""
            INSERT INTO hottopic.investment_lead_sources(lead_id,material_id,content_hash,role,created_at)
            VALUES('delayed','source-1','hash','evidence',now())
        """)
    assert store.poll(int(removed["cursor"]))["items"] == []
    sources = store.sources("delayed")
    assert len(sources) == 1 and sources[0]["url"] == "https://x.com/fixture/status/1"


def test_feed_paginates_without_losing_events(database):
    store = FeedStore()
    store.initialize()
    with psycopg.connect(database) as conn:
        conn.execute("""
            INSERT INTO x_agent_feed.events(event_key,kind,item_id,occurred_at,payload)
            SELECT 'test:'||i,'call','test:'||i,now(),'{}'::jsonb FROM generate_series(1,205) i
        """)
    initial = store.poll(None)
    assert len(initial["items"]) == 20 and not initial["hasMore"]
    first = store.poll(0)
    assert len(first["items"]) == 100 and first["hasMore"]
    second = store.poll(int(first["cursor"]))
    assert len(second["items"]) == 100 and second["hasMore"]
    third = store.poll(int(second["cursor"]))
    assert len(third["items"]) == 5 and not third["hasMore"]
    ids = {item["id"] for page in (first, second, third) for item in page["items"]}
    assert len(ids) == 205



def test_investment_cutover_resets_feed_and_publishes_v6(database):
    psql = shutil.which("psql")
    if not psql:
        pytest.skip("psql is required to run the cutover script")
    script = Path(__file__).resolve().parents[1] / "scripts" / "reset_investment_leads_postgres.sql"
    store = FeedStore()
    store.initialize()
    with psycopg.connect(database) as conn:
        conn.execute("INSERT INTO hottopic.investment_leads_meta(singleton_key,capture_started_at) VALUES('global',now())")
        save_lead(conn, "old")
        save_call(conn, "call-to-keep")
    before = store.poll(None)
    assert any(item["id"] == "lead:old" for item in before["items"])

    def cutover(activate):
        return subprocess.run(
            [psql, "-X", database, "-v", f"activate={activate}", "-f", str(script)],
            capture_output=True, text=True, check=False,
        )

    result = cutover("off")
    assert result.returncode == 0, result.stderr
    assert [item["kind"] for item in store.poll(None)["items"]] == ["call"]
    after = store.poll(int(before["cursor"]))
    assert [(item["id"], item["deleted"]) for item in after["items"]] == [("lead:old", True)]
    result = cutover("on")
    assert result.returncode == 0, result.stderr
    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT capture_started_at <= now() FROM hottopic.investment_leads_meta").fetchone()[0]
        save_lead(conn, "new", prompt_version="investment_leads_derive_v6")
    assert [item["id"] for item in store.poll(int(after["cursor"]))["items"]] == ["lead:new"]


def test_feed_http_requires_private_token():
    class Store:
        def poll(self, after):
            return {"cursor": str(after), "items": [], "hasMore": False}

    server = FeedServer(("127.0.0.1", 0), Store(), "fixture-token")
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        def request(path, token=None):
            client = HTTPConnection(*server.server_address)
            try:
                client.request("GET", path, headers={"Authorization": f"Bearer {token}"} if token else {})
                response = client.getresponse()
                return response.status, json.loads(response.read())
            finally:
                client.close()
        assert request("/x-agent-feed/items")[0] == 401
        assert request("/x-agent-feed/items?after=-1", "fixture-token")[0] == 400
        assert request("/x-agent-feed/items?after=12", "fixture-token") == (200, {"cursor": "12", "items": [], "hasMore": False})
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
