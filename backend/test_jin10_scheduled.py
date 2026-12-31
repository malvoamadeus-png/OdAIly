from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg import sql

from packages.common.config import XProcessingSettings
from packages.common.pg_runtime import close_postgres_pools
from packages.jin10_monitor.models import Jin10Item
from packages.jin10_monitor.repository import PostgresJin10MonitorRepository
from packages.jin10_scheduled.copy import format_original
from packages.jin10_scheduled.store import ScheduledJin10Store
from packages.jin10_scheduled.timing import IDLE_LIMIT
from packages.jin10_scheduled.worker import parse_review
from packages.local_pipeline.processor import LocalPipelineProcessor
from packages.x_processing.formatter import DraftBrief
from packages.x_processing.repository import PostgresXProcessingRepository
from packages.x_processing.worker import XProcessingWorker, forced_manual_review_reason_code


@pytest.fixture
def scheduled_store(monkeypatch):
    admin_dsn = os.getenv("ODAILY_TEST_POSTGRES_DSN")
    if not admin_dsn:
        pytest.skip("ODAILY_TEST_POSTGRES_DSN must point to an isolated test database")
    database = f"odaily_scheduled_{uuid.uuid4().hex[:16]}"
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    monkeypatch.setenv("ODAILY_POSTGRES_DSN", psycopg.conninfo.make_conninfo(admin_dsn, dbname=database))
    monkeypatch.setenv("ODAILY_DRY_RUN", "true")
    try:
        repository = PostgresXProcessingRepository()
        repository.init_schema()
        store = ScheduledJin10Store()
        store.initialize()
        store.initialize()
        yield store, repository
    finally:
        close_postgres_pools()
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))


def new_event(store, starts_at, *, auto=False):
    return store.create(
        topic="黄仁勋出席美国参议院听证会",
        scheduled_at=starts_at + timedelta(seconds=30),
        allow_auto_publish=auto,
        actor="editor@example.test",
    )


def new_item(item_id, at):
    return Jin10Item(
        source_item_id=item_id, title="黄仁勋：NVIDIA 维持预测",
        content="黄仁勋在听证会上表示，NVIDIA暂时维持100亿美元预测。（金十）",
        published_at=at,
    )


def test_scheduled_jin10_reuses_task_identity_and_skips_writer_one(scheduled_store):
    store, repository = scheduled_store
    start = datetime.now(UTC) - timedelta(minutes=7)
    event_id = new_event(store, start)
    normal = PostgresJin10MonitorRepository()
    normal.init_schema()
    old = new_item("earlier", start - timedelta(seconds=1))
    item = new_item("item-1", start)
    duplicate = new_item("ordinary-jin10", start)
    regular_task_id = normal.save_task(duplicate)
    assert store.due(start - timedelta(seconds=1)) == []
    event, = store.due(start)
    store.record_poll(event, at=start, items=[old, duplicate, item])
    batch, same_event_context = store.review_batch(start)
    assert same_event_context == []
    assert {r["source_item_id"] for r in batch} == {duplicate.source_item_id, item.source_item_id}
    for row in batch:
        store.record_review(row, matches=True, reason="属于指定听证会")
    outbox, = store.outbox(start)
    task = repository.get_task(outbox["task_id"])
    assert task.status == "judged"
    assert task.metadata["jin10_scheduled_event_id"] == event_id
    assert repository.get_task(regular_task_id).status == "pending"
    assert normal.save_task(item) == task.id
    assert LocalPipelineProcessor._write_flow_sequence(None, task) == ["search", "format_publish", "publish"]
    assert forced_manual_review_reason_code(task) == "jin10_scheduled_manual_review"
    store.record_enqueue(outbox, start, None)
    assert store.outbox(start) == []
    assert store.dashboard(start + timedelta(minutes=5))["events"][0]["poll_interval_seconds"] == 30

    assert repository.claim_task_by_id("search", task_id=task.id, worker_id="test-search")
    repository.complete_search_ready(
        task.id, candidate_id=0, result={"is_duplicate": False, "decision": "new_event"}, ready_to_format=True,
    )
    after_search = datetime.now(UTC)
    store.due(after_search)
    dashboard = store.dashboard(after_search)
    assert dashboard["events"][0]["poll_interval_seconds"] == 10
    assert dashboard["events"][0]["last_match_at"] is not None
    assert {m["decision"] for m in dashboard["matches"]} == {"match", "duplicate_source"}

    task = repository.claim_task_by_id("format_publish", task_id=task.id, worker_id="test-format")
    assert task is not None
    XProcessingWorker(
        stage="format_publish", repository=repository, settings=XProcessingSettings(dry_run=True),
    )._run_format_publish(task)
    pipeline = repository.get_pipeline(task.id)
    assert pipeline.draft_title is None
    assert pipeline.write_completed_at is None
    assert repository.get_task(task.id).status == "publisher_pending"
    assert pipeline.final_title == "黄仁勋：NVIDIA 维持预测"
    assert pipeline.final_content == "Odaily星球日报讯 黄仁勋在听证会上表示，NVIDIA 暂时维持 100 亿美元预测。（金十）"


def test_scheduled_jin10_polling_boundaries_restart_and_fetch_error(scheduled_store):
    store, _ = scheduled_store
    start = datetime.now(UTC)
    event_id = new_event(store, start, auto=True)
    assert store.dashboard(start)["events"][0]["allow_auto_publish"] is True
    for after, seconds in [(0, 10), (300, 30), (600, 60)]:
        now = start + timedelta(seconds=after)
        event, = store.due(now)
        assert store.dashboard(now)["events"][0]["poll_interval_seconds"] == seconds
        store.record_poll(event, at=now, items=[])
    deadline = start + IDLE_LIMIT
    assert store.due(deadline) == []
    assert store.dashboard(deadline)["events"][0]["stop_reason"] == "quiet"
    assert store.extend(event_id, deadline)
    event, = store.due(deadline)
    assert store.dashboard(deadline)["events"][0]["poll_interval_seconds"] == 10
    store.record_poll(event, at=deadline, items=[], error="timeout")
    assert store.due(deadline + IDLE_LIMIT) == []
    assert store.dashboard(deadline + IDLE_LIMIT)["events"][0]["stop_reason"] == "fetch_error"


def test_scheduled_jin10_judge_requires_one_decision_per_item():
    raw = '{"items":[{"index":1,"matches":false,"reason":"预告"},{"index":0,"matches":true,"reason":"场内新进展"}]}'
    assert parse_review(raw, 2) == [(True, "场内新进展"), (False, "预告")]
    with pytest.raises(ValueError):
        parse_review(raw.replace('"index":1', '"index":0'), 2)


def test_format_original_strips_jin10_bracket_title_and_dateline_prefix():
    formatted = format_original(
        DraftBrief(
            title="美联储官员淡化11月非农负增长的信号意义",
            content="【美联储官员淡化11月非农负增长的信号意义】金十数据12月31日讯，美联储12月会议纪要显示，劳动力市场总体稳定。（金十）",
        )
    )
    assert formatted.title == "美联储官员淡化11月非农负增长的信号意义"
    assert formatted.content == "Odaily星球日报讯 美联储 12 月会议纪要显示，劳动力市场总体稳定。（金十）"

    futures = format_original(
        DraftBrief(
            title="电池级碳酸锂价格上涨",
            content="【电池级碳酸锂价格上涨】金十期货12月2日讯：据Mysteel数据显示，中间价报86650元/吨。",
        )
    )
    assert futures.content == "Odaily星球日报讯 据 Mysteel 数据显示，中间价报 86650 元/吨。（金十）"

    dateline_only = format_original(
        DraftBrief(
            title="美/日站上160关口",
            content="金十数据12月1日讯，美元兑日元USD/JPY站上160。",
        )
    )
    assert dateline_only.content == "Odaily星球日报讯 美元兑日元 USD/JPY 站上 160。（金十）"

    matching_bracket_only = format_original(
        DraftBrief(
            title="俄国防部发布通报",
            content="【俄国防部发布通报】俄罗斯国防部1日发布通报称相关目标遇袭。",
        )
    )
    assert matching_bracket_only.content == "Odaily星球日报讯 俄罗斯国防部 1 日发布通报称相关目标遇袭。（金十）"

    non_matching_bracket = format_original(
        DraftBrief(
            title="美联储宣布加息25个基点",
            content="【快讯】美联储宣布加息25个基点，市场关注【后续指引】。",
        )
    )
    assert non_matching_bracket.content == "Odaily星球日报讯 【快讯】美联储宣布加息 25 个基点，市场关注【后续指引】。（金十）"

    missing_title = format_original(
        DraftBrief(
            title="",
            content="【美联储会议纪要发布】金十数据12月31日讯，官员们维持鹰派立场。",
        )
    )
    assert missing_title.title == "美联储会议纪要发布"
    assert missing_title.content == "Odaily星球日报讯 官员们维持鹰派立场。（金十）"

    already_prefixed = format_original(
        DraftBrief(
            title="美联储官员淡化11月非农负增长的信号意义",
            content="Odaily星球日报讯 【美联储官员淡化 11 月非农负增长的信号意义】金十数据 12 月 31 日讯，美联储 12 月会议纪要显示，劳动力市场总体稳定。（金十）",
        )
    )
    assert already_prefixed.content == "Odaily星球日报讯 美联储 12 月会议纪要显示，劳动力市场总体稳定。（金十）"

    degenerate = format_original(
        DraftBrief(
            title="空正文保护",
            content="【空正文保护】金十数据12月31日讯，（金十）",
        )
    )
    assert degenerate.content == "Odaily星球日报讯 【空正文保护】金十数据 12 月 31 日讯，。（金十）"
