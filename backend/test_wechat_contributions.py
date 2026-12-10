from __future__ import annotations

from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from http.client import HTTPConnection
import json
from threading import Thread
from types import SimpleNamespace
from typing import Any

from packages.editor_plugin_api import EditorPluginApiServer
from packages.wechat_contributions.matcher import WeChatContributionMatcher
from packages.wechat_contributions.matching import (
    build_default_alias_map,
    find_best_newsflash_match,
    normalize_sender_name,
    resolve_contributor_person_key,
    title_similarity,
)


def test_resolve_all_ten_confirmed_wechat_nicknames() -> None:
    cases = [
        ("Asher", "asher"),
        ("Azuma", "azuma"),
        ("Dc.", "dc"),
        ("Dc", "dc"),
        ("golem", "golem"),
        ("知行合一", "harbour"),
        ("OCC名誉署长ᠰᠡᠷᠭᠦᠯᠡᠩ", "leo"),
        ("OCC名誉署长", "leo"),
        ("OCC名誉署长...", "leo"),
        ("Lorne", "malvo"),
        ("shark", "shark"),
        ("Wenser.", "wenser"),
        ("Wenser", "wenser"),
        ("干炸小黄鱼", "zoey"),
    ]
    alias_map = build_default_alias_map()
    for raw_name, expected in cases:
        assert (
            resolve_contributor_person_key(raw_name, alias_map=alias_map) == expected
        ), f"Failed for {raw_name}"

    assert (
        resolve_contributor_person_key(
            "", is_self=True, self_person_key="malvo", alias_map=alias_map
        )
        == "malvo"
    )
    assert normalize_sender_name("OCC名誉署长ᠰᠡᠷᠭᠦᠯᠡᠩ") == "occ名誉署长"


def test_title_similarity_and_matching_threshold() -> None:
    candidate = "某账户购入61.2万美元CS2PGLMajor新加坡淘汰赛NAVI战胜FUT"
    published = "某账户购入61.2万美元CS2 PGL Major新加坡淘汰赛NAVI战胜FUT"
    assert title_similarity(candidate, published) == 1.0

    slightly_edited = "某账户购入约61.2万美元CS2 PGL Major新加坡淘汰赛NAVI战胜FUT"
    assert title_similarity(candidate, slightly_edited) >= 0.80

    no_blank_line_candidate = published + "在PGLMajorSingapore2026预测事件中亏损530万美元"
    assert title_similarity(no_blank_line_candidate, published) == 1.0

    shark_share_card_title = (
        '某账户购入61.2万美元CS2PGLMajor新加坡淘汰赛NAVI战胜FUT'
        'PPP预测市场工具监测显示，在"PGL Major Singapore 2026"'
    )
    assert title_similarity(shark_share_card_title, candidate) == 1.0
    assert title_similarity(candidate, shark_share_card_title) == 1.0

    harbour_title = "憨巴龙王：已清仓BTC现货及期权，或在BTC跌至4.3万美元下方时考虑重新买入"
    shark_truncated_card = (
        "憨巴龙王：已清仓BTC现货及期权，或在BTC跌至4.3万美元下方时考虑.."
        "Odaily星球日报讯交易员憨巴龙王（@dotyyds1234）在X"
    )
    assert title_similarity(harbour_title, shark_truncated_card) == 1.0
    assert title_similarity(shark_truncated_card, harbour_title) == 1.0

    refs = [
        {"source_item_id": "545276", "title": "21Shares过去4小时接收价值1015万美元的BTC和ETH"},
        {"source_item_id": "545275", "title": published},
    ]
    matched = find_best_newsflash_match(candidate, refs, threshold=0.80)
    assert matched is not None
    assert matched[0]["source_item_id"] == "545275"
    assert matched[1] == 1.0

    assert find_best_newsflash_match("完全不相关的一条宏观消息标题", refs, threshold=0.80) is None


def test_cross_sender_deduplication_keeps_earliest_contributor(monkeypatch) -> None:
    from packages.wechat_contributions.repository import PostgresWeChatContributionRepository

    existing_leo = {
        "id": 1,
        "group_name": "快讯新群0613",
        "sender_raw": "OCC名誉署长",
        "is_self": False,
        "sender_person_key": "leo",
        "title": "某账户购入61.2万美元CS2PGLMajor新加坡淘汰赛NAVI战胜FUT",
    }

    class _FakeCursor:
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self._rows = rows

        def fetchall(self) -> list[dict[str, Any]]:
            return self._rows

    class _FakeTx:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class _FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def transaction(self):
            return _FakeTx()

        def execute(self, query: str, params: tuple[Any, ...]):
            if "INSERT INTO" in query:
                raise AssertionError("Duplicate cross-sender share must not insert a new candidate")
            return _FakeCursor([existing_leo])

    repo = PostgresWeChatContributionRepository("dbname=test", initialize=False)
    monkeypatch.setattr(repo, "_connect", lambda: _FakeConn())

    res = repo.ingest_candidate(
        group_name="快讯新群0613",
        sender_raw="shark",
        is_self=False,
        sender_person_key="shark",
        title='某账户购入61.2万美元CS2PGLMajor新加坡淘汰赛NAVI战胜FUTPPP预测市场工具监测显示，在"PGL Major Singapore 2026"',
        line_count=7,
    )
    assert res["id"] == 1
    assert res["sender_person_key"] == "leo"
    assert res["deduplicated"] is True


class _FakeContributionRepo:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.updates: list[tuple[int, dict[str, Any]]] = []
        self.deleted: list[int] = []

    def claim_due_candidates(self, limit: int = 20) -> list[dict[str, Any]]:
        return list(self.rows[:limit])

    def update_match_result(self, candidate_id: int, **kwargs: Any) -> None:
        self.updates.append((candidate_id, kwargs))
        for row in self.rows:
            if row["id"] == candidate_id:
                row.update({k: v for k, v in kwargs.items() if v is not None})

    def delete_candidate(self, candidate_id: int) -> None:
        self.deleted.append(candidate_id)
        self.rows = [row for row in self.rows if row["id"] != candidate_id]


class _FakeNewsflashOps:
    def __init__(self) -> None:
        self.calls: list[tuple[dict[str, Any], str]] = []

    def update_newsflash(self, payload: dict[str, Any], *, actor_email: str) -> dict[str, Any]:
        self.calls.append((payload, actor_email))
        return {"source_item_id": payload["source_item_id"]}


def test_matcher_attributes_contribution_without_touching_operator_or_overwriting() -> None:
    now = datetime.now(UTC)
    rows = [
        {
            "id": 1,
            "group_name": "快讯新群0613",
            "sender_raw": "OCC名誉署长",
            "is_self": False,
            "sender_person_key": None,
            "title": "某账户购入61.2万美元CS2PGLMajor新加坡淘汰赛NAVI战胜FUT",
            "captured_at": now - timedelta(minutes=6),
            "received_at": now - timedelta(minutes=6),
            "status": "pending",
        },
        {
            "id": 2,
            "group_name": "快讯新群0613",
            "sender_raw": "知行合一",
            "is_self": False,
            "sender_person_key": "harbour",
            "title": "已经人工标记过的标题",
            "captured_at": now - timedelta(minutes=6),
            "received_at": now - timedelta(minutes=6),
            "status": "pending",
        },
        {
            "id": 3,
            "group_name": "快讯新群0613",
            "sender_raw": "Wenser.",
            "is_self": False,
            "sender_person_key": "wenser",
            "title": "尚未发布到官网的标题",
            "captured_at": now - timedelta(minutes=6),
            "received_at": now - timedelta(minutes=6),
            "status": "pending",
        },
        {
            "id": 4,
            "group_name": "快讯新群0613",
            "sender_raw": "路人甲乙丙",
            "is_self": False,
            "sender_person_key": None,
            "title": "未知发送者标题",
            "captured_at": now - timedelta(minutes=6),
            "received_at": now - timedelta(minutes=6),
            "status": "pending",
        },
    ]
    repo = _FakeContributionRepo(rows)
    ops = _FakeNewsflashOps()
    matcher = WeChatContributionMatcher(
        repo,
        ops,
        reference_loader=lambda _start, _end: [
            {"source_item_id": "545275", "title": "某账户购入61.2万美元CS2 PGL Major新加坡淘汰赛NAVI战胜FUT"},
            {"source_item_id": "545274", "title": "已经人工标记过的标题"},
        ],
        fact_loader=lambda sid: (
            {"is_contribution": True, "contributor_person_key": "zoey"} if sid == "545274" else None
        ),
        alias_loader=build_default_alias_map,
    )

    stats = matcher.process_due(limit=10)
    assert stats == {"checked": 4, "matched": 1, "discarded": 1, "unmapped": 1, "skipped": 1}

    assert len(ops.calls) == 1
    payload, actor = ops.calls[0]
    assert actor == "wechat-contribution@system"
    assert payload == {
        "source_item_id": "545275",
        "patch": {
            "is_contribution": True,
            "contributor_person_key": "leo",
            "contribution_type": "regular",
        },
    }
    assert rows[0]["status"] == "matched"
    assert rows[1]["status"] == "skipped_already_marked"
    assert repo.deleted == [3]
    assert rows[3]["status"] == "unmapped"


class _FakeWeChatIngestService:
    def __init__(self, token: str) -> None:
        self.api_settings = SimpleNamespace(
            cors_allow_origin="*",
            wechat_contribution_api_token=token,
            newsflash_export_api_token="",
        )
        self.ingested: list[dict[str, Any]] = []

    def ingest_wechat_contribution(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.ingested.append(payload)
        return {"id": 99, "deduplicated": False, **payload}

    def list_wechat_contributions(self, *, limit: int = 50) -> dict[str, Any]:
        return {"items": self.ingested[:limit]}


def test_wechat_contribution_routes_enforce_bearer_token() -> None:
    service = _FakeWeChatIngestService(token="secret-token-123")
    server = EditorPluginApiServer(("127.0.0.1", 0), service)  # type: ignore[arg-type]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
        conn.request(
            "POST",
            "/internal/wechat-contributions/ingest",
            body=json.dumps({"group_name": "快讯新群0613", "sender_raw": "Lorne", "title": "测试标题", "line_count": 6}),
            headers={"Content-Type": "application/json", "Authorization": "Bearer wrong-token"},
        )
        resp = conn.getresponse()
        assert resp.status == HTTPStatus.UNAUTHORIZED
        conn.close()

        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
        conn.request(
            "POST",
            "/internal/wechat-contributions/ingest",
            body=json.dumps({"group_name": "快讯新群0613", "sender_raw": "Lorne", "title": "测试标题", "line_count": 6}),
            headers={"Content-Type": "application/json", "Authorization": "Bearer secret-token-123"},
        )
        resp = conn.getresponse()
        assert resp.status == HTTPStatus.OK
        body = json.loads(resp.read())
        assert body["ok"] is True
        assert body["data"]["id"] == 99
        conn.close()

        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
        conn.request(
            "GET",
            "/internal/wechat-contributions/recent?limit=10",
            headers={"Authorization": "Bearer secret-token-123"},
        )
        resp = conn.getresponse()
        assert resp.status == HTTPStatus.OK
        recent_body = json.loads(resp.read())
        assert len(recent_body["data"]["items"]) == 1
        conn.close()
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()
