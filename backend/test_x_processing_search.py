from __future__ import annotations

import json
import math
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from packages.common.config import XProcessingSettings
from packages.x_processing.hyperliquid_trade_recall import (
    TRADE_FACT_KEY, TRADE_FACT_MAX_BYTES, TRADE_FACT_TTL_MS, add_trade_alias, build_trade_fact,
    trade_recall_candidates,
)
from packages.x_processing.models import HYPERLIQUID_SOURCE, PromptTemplateVersion, TaskRecord
from packages.x_processing.searcher import SearchCache, SearchDocument, SearchMatch, build_ai_review_prompt
from packages.x_processing.sqlite_repository import SQLiteXProcessingRepository
from packages.x_processing.worker import XProcessingWorker, build_structured_writer_prompt


def _vector(similarity: float) -> list[float]:
    return [similarity, math.sqrt(1.0 - similarity**2)]


class FakeEmbeddingService:
    cache = None

    def __init__(self, vectors: dict[tuple[str, str], list[float]]) -> None:
        self.vectors = vectors

    def embed_one(self, *, cache_key: str, text: str) -> list[float]:
        return [1.0, 0.0]

    def embed_documents(
        self,
        documents: list[SearchDocument],
    ) -> list[tuple[SearchDocument, list[float]]]:
        return [(document, self.vectors[(document.doc_type, document.doc_id)]) for document in documents]


class StrategyDuplicateAI:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def generate_text(self, **kwargs: object) -> str:
        prompt = str(kwargs["prompt"])
        self.prompts.append(prompt)
        if "斥资3.7亿美元，Strategy上周增持4603枚比特币" in prompt:
            return json.dumps(
                {
                    "decision": "duplicate",
                    "target_type": "recent_processed",
                    "target_id": "29558",
                    "new_facts": [],
                    "reason": "same_event_no_new_facts",
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "decision": "new_event",
                "target_type": "none",
                "target_id": "",
                "new_facts": [],
                "reason": "different_event",
            },
            ensure_ascii=False,
        )


def _seed_task(database_path: Path, task: TaskRecord) -> None:
    with sqlite3.connect(database_path) as conn:
        conn.execute(
            """
            INSERT INTO tasks(
                id, source, source_item_id, source_url, title, content,
                published_at, raw_payload, metadata, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, '{}', '{}', ?)
            """,
            (
                task.id,
                task.source,
                task.source_item_id,
                task.source_url,
                task.title,
                task.content,
                task.published_at.isoformat() if task.published_at else None,
                task.status,
            ),
        )
        conn.commit()


def _seed_candidate(database_path: Path, *, candidate_id: int, title: str, content: str) -> None:
    with sqlite3.connect(database_path) as conn:
        conn.execute(
            """
            INSERT INTO search_event_candidates(
                id, status, title, content, content_hash, metadata, expires_at
            ) VALUES (?, 'active', ?, ?, ?, '{}', ?)
            """,
            (
                candidate_id,
                title,
                content,
                f"candidate-{candidate_id}",
                (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            ),
        )
        conn.commit()


_TRADE_ADDRESS = "0x" + "a" * 36 + "b234"


def _trade_event(last_ms: int, *, size: str = "-500") -> dict:
    return {
        "addresses": [_TRADE_ADDRESS], "coin": "BTC",
        "evidence": {"previous_position": None, "position": {"size": size},
                     "actions": {"first_fill_ms": last_ms - 3000, "last_fill_ms": last_ms}},
    }


@pytest.mark.parametrize("reopened", [False, True])
def test_hyperliquid_trade_recall_enters_single_ai_review_below_vector_cutoff(tmp_path, monkeypatch, reopened):
    now = datetime.now(UTC)
    db = tmp_path / "main.sqlite"
    repo = SQLiteXProcessingRepository(db)
    monkeypatch.setattr("packages.x_processing.worker._search_cache_path_for_repository",
                        lambda _: tmp_path / "search.sqlite")
    previous = TaskRecord(
        id=100, source=HYPERLIQUID_SOURCE, source_item_id="earlier-monitor", source_url=None,
        title="BTC 有历史亮点地址的重要操作", content=f"地址：{_TRADE_ADDRESS}，持有500枚BTC空单。",
        raw_payload=_trade_event(int((now - timedelta(minutes=54)).timestamp() * 1000)),
    )
    _seed_candidate(db, candidate_id=10, title=previous.title, content=previous.content)
    text = "River Pilot (@RiverPilot) opened a 40x short on 500 $BTC."
    if reopened:
        text += " He closed the earlier short in full and opened this separate position just now."
    query = TaskRecord(id=200, source="x", source_item_id="later-x", source_url=None,
                       title=None, content=text, published_at=now, status="judged")
    _seed_task(db, query)

    class Review:
        prompts: list[str] = []

        def generate_text(self, **kwargs):
            prompt = kwargs["prompt"]
            self.prompts.append(prompt)
            assert "类型：recent_processed\nID：10" in prompt
            assert "RiverPilot" in prompt and '"before":"0","after":"-500"' in prompt
            assert "相似度：0.3000" in prompt and prompt.count("【候选") == 6
            if reopened:
                assert "closed the earlier short in full" in prompt
                return json.dumps({"decision": "new_event", "target_type": "none", "target_id": "",
                                   "new_facts": [], "reason": "different_event"})
            return json.dumps({"decision": "duplicate", "target_type": "recent_processed", "target_id": "10",
                               "new_facts": [], "reason": "same_event_no_new_facts"})

    ai = Review()
    vectors = {("recent_processed", "10"): _vector(.30)}
    vectors.update({("recent_processed", str(index)): _vector(.40 + index / 1000) for index in range(11, 16)})
    worker = XProcessingWorker(stage="search", repository=repo, settings=XProcessingSettings(),
                              search_embedding_service=FakeEmbeddingService(vectors), search_ai_client=ai)
    monkeypatch.setattr(worker, "_hyperliquid_news_store", lambda: SimpleNamespace(
        metadata=lambda key, default: {"origin": "manual", "note": "RiverPilot"}))
    worker._mirror_active_candidate(task=previous, candidate_id=10)
    cache = worker._search_cache()
    assert cache is not None
    active = cache.list_active_candidate_documents()[0]
    assert active.metadata[TRADE_FACT_KEY]["alias"] == "RiverPilot"
    assert len(json.dumps(active.metadata[TRADE_FACT_KEY], ensure_ascii=False).encode()) <= TRADE_FACT_MAX_BYTES
    cache.promote_candidate_for_task(task_id=100, retention_seconds=86_400, release_reason="ready_review")
    for index in range(11, 16):
        cache.upsert_document(SearchDocument(
            doc_type="recent_processed", doc_id=str(index), title="近期比特币仓位",
            content="另一笔比特币交易。", source="candidate", task_id=1000 + index, candidate_id=index,
            status="active", expires_at=now + timedelta(hours=1)))

    result = worker.run_once()
    assert result.failed == 0 and len(ai.prompts) == 1
    assert repo.get_task(query.id).status == ("deduped" if reopened else "duplicate")
    search = repo.get_pipeline(query.id).search_result
    assert search["decision"] == ("new_event" if reopened else "duplicate")
    assert [match["target_id"] for match in search["observed_matches"] if match.get("trade_recalled")] == ["10"]
    with sqlite3.connect(db) as conn:
        audit = json.loads(conn.execute(
            "SELECT rule_json FROM x_processing_attempts WHERE task_id=? AND stage='search'", (query.id,)
        ).fetchone()[0])
    assert "短期缓存，归档省略" in audit["prompt"]
    assert '"before":"0","after":"-500"' not in audit["prompt"]


def test_trade_recall_expires_and_cleanup_keeps_the_existing_document(tmp_path):
    now = datetime.now(UTC)
    now_ms = int(now.timestamp() * 1000)
    old_ms = now_ms - TRADE_FACT_TTL_MS - 1000
    cache = SearchCache(tmp_path / "search.sqlite")
    for doc_id, last_ms in (("old", old_ms), ("recent", now_ms - 60_000)):
        built = build_trade_fact(_trade_event(last_ms), now_ms=last_ms)
        assert built is not None
        cached = add_trade_alias(built, {"origin": "manual", "note": "RiverPilot"})
        cache.upsert_document(SearchDocument(
            doc_type="recent_processed", doc_id=doc_id, title="BTC 仓位",
            content="监控摘要", source="candidate", status="active",
            expires_at=now + timedelta(hours=12), metadata={TRADE_FACT_KEY: cached, "source": HYPERLIQUID_SOURCE},
        ))
    query = SearchDocument(doc_type="task", doc_id="x", title=None,
                           content="River Pilot again shorted 500 BTC.", source="x", published_at=now)
    docs = cache.list_recent_processed_documents()
    assert {doc.doc_id for doc in docs} == {"old", "recent"}
    assert [doc.doc_id for doc in trade_recall_candidates(query, docs, now_ms=now_ms)] == ["recent"]
    cache.maintain(dry_run=True, convert_legacy=False)
    assert all(TRADE_FACT_KEY in doc.metadata for doc in cache.list_recent_processed_documents())
    cache.maintain(dry_run=False, convert_legacy=False)
    by_id = {doc.doc_id: doc for doc in cache.list_recent_processed_documents()}
    assert TRADE_FACT_KEY not in by_id["old"].metadata and by_id["old"].content == "监控摘要"
    assert TRADE_FACT_KEY in by_id["recent"].metadata


def test_trade_recall_caps_matches_and_requires_one_wallet_for_an_alias():
    now = datetime.now(UTC)
    now_ms = int(now.timestamp() * 1000)
    query = SearchDocument(doc_type="task", doc_id="x", title=None,
                           content="River Pilot shorted 500 BTC.", source="x", published_at=now)
    documents = []
    for index, size in enumerate(("-500", "-500", "-700", "-900"), start=1):
        last = now_ms - (5 - index) * 60_000
        facts = add_trade_alias(build_trade_fact(_trade_event(last, size=size), now_ms=now_ms),
                                {"origin": "manual", "note": "RiverPilot"})
        documents.append(SearchDocument(doc_type="recent_processed", doc_id=str(index), title=None,
                                        content="", source="candidate", metadata={TRADE_FACT_KEY: facts}))

    assert [hit.doc_id for hit in trade_recall_candidates(query, documents, now_ms=now_ms)] == ["2", "1"]
    other_wallet = dict(documents[0].metadata[TRADE_FACT_KEY], address="0x" + "b" * 40)
    documents.append(SearchDocument(doc_type="recent_processed", doc_id="other", title=None,
                                    content="", source="candidate", metadata={TRADE_FACT_KEY: other_wallet}))
    assert trade_recall_candidates(query, documents, now_ms=now_ms) == []


def test_search_blocks_strategy_purchase_when_duplicate_is_not_top_one(
    tmp_path: Path,
    monkeypatch,
) -> None:
    now = datetime.now(UTC)
    database_path = tmp_path / "odaily.sqlite"
    search_cache_path = tmp_path / "searcher.sqlite"
    repository = SQLiteXProcessingRepository(database_path)
    query = TaskRecord(
        id=598005,
        source="x",
        source_item_id="2094396214578139215",
        source_url="https://x.com/BTCtreasuries/status/2094396214578139215",
        title="持仓达84.505万枚比特币，Strategy 10周来首次增持4603枚",
        content="Strategy时隔10周首次增持4603枚比特币，持仓达到84.505万枚。",
        published_at=now,
        status="judged",
    )
    _seed_task(database_path, query)
    _seed_candidate(
        database_path,
        candidate_id=29558,
        title="斥资3.7亿美元，Strategy上周增持4603枚比特币",
        content="Strategy上周购买4603枚比特币，持仓达到84.505万枚。",
    )

    monkeypatch.setattr(
        "packages.x_processing.worker._search_cache_path_for_repository",
        lambda _repository: search_cache_path,
    )
    vectors = {
        ("odaily_reference", "514025"): _vector(0.745165),
        ("recent_processed", "29562"): _vector(0.671646),
        ("recent_processed", "29558"): _vector(0.639691),
    }
    ai_client = StrategyDuplicateAI()
    worker = XProcessingWorker(
        stage="search",
        repository=repository,
        settings=XProcessingSettings(search_batch_ai_review_threshold=0.60),
        search_embedding_service=FakeEmbeddingService(vectors),
        search_ai_client=ai_client,
    )
    cache = worker._search_cache()
    assert cache is not None
    cache.upsert_document(
        SearchDocument(
            doc_type="odaily_reference",
            doc_id="514025",
            title="Strategy比特币持仓盈利超28亿美元，持有84.04万枚比特币",
            content="Strategy持有84.04万枚比特币，当前浮盈超过28亿美元。",
            source="odaily",
            published_at=now - timedelta(hours=1),
        )
    )
    cache.upsert_document(
        SearchDocument(
            doc_type="recent_processed",
            doc_id="29562",
            title="Strive拟通过发行优先股筹集资金增持比特币",
            content="Strive计划募资并增持比特币。",
            source="candidate",
            task_id=597990,
            candidate_id=29562,
            status="active",
            created_at=now - timedelta(minutes=8),
            updated_at=now - timedelta(minutes=8),
            expires_at=now + timedelta(minutes=22),
        )
    )
    cache.upsert_document(
        SearchDocument(
            doc_type="recent_processed",
            doc_id="29558",
            title="斥资3.7亿美元，Strategy上周增持4603枚比特币",
            content="Strategy上周购买4603枚比特币，耗资约3.697亿美元，持仓达到84.505万枚。",
            source="candidate",
            task_id=597952,
            candidate_id=29558,
            status="active",
            created_at=now - timedelta(minutes=4),
            updated_at=now - timedelta(minutes=4),
            expires_at=now + timedelta(minutes=26),
        )
    )

    result = worker.run_once()
    assert result.failed == 0
    assert repository.get_task(query.id).status == "duplicate"
    assert repository.get_pipeline(query.id).candidate_id == 29558
    search_result = repository.get_pipeline(query.id).search_result
    assert search_result["duplicate_target"] == {
        "target_type": "recent_processed",
        "target_id": "29558",
        "candidate_id": 29558,
        "title": "斥资3.7亿美元，Strategy上周增持4603枚比特币",
        "source_url": None,
        "content": "Strategy上周购买4603枚比特币，耗资约3.697亿美元，持仓达到84.505万枚。",
        "similarity": 0.639691,
    }
    assert len(ai_client.prompts) == 1
    assert "514025" in ai_client.prompts[0]
    assert "29558" in ai_client.prompts[0]


def test_search_allows_strategy_purchase_when_only_old_holding_report_matches(
    tmp_path: Path,
    monkeypatch,
) -> None:
    now = datetime.now(UTC)
    database_path = tmp_path / "odaily.sqlite"
    search_cache_path = tmp_path / "searcher.sqlite"
    repository = SQLiteXProcessingRepository(database_path)
    query = TaskRecord(
        id=598005,
        source="x",
        source_item_id="2094396214578139215",
        source_url="https://x.com/BTCtreasuries/status/2094396214578139215",
        title="持仓达84.505万枚比特币，Strategy 10周来首次增持4603枚",
        content="Strategy时隔10周首次增持4603枚比特币，持仓达到84.505万枚。",
        published_at=now,
        status="judged",
    )
    _seed_task(database_path, query)
    monkeypatch.setattr(
        "packages.x_processing.worker._search_cache_path_for_repository",
        lambda _repository: search_cache_path,
    )
    ai_client = StrategyDuplicateAI()
    worker = XProcessingWorker(
        stage="search",
        repository=repository,
        settings=XProcessingSettings(search_batch_ai_review_threshold=0.60),
        search_embedding_service=FakeEmbeddingService(
            {("odaily_reference", "514025"): _vector(0.745165)}
        ),
        search_ai_client=ai_client,
    )
    cache = worker._search_cache()
    assert cache is not None
    cache.upsert_document(
        SearchDocument(
            doc_type="odaily_reference",
            doc_id="514025",
            title="Strategy比特币持仓盈利超28亿美元，持有84.04万枚比特币",
            content="Strategy持有84.04万枚比特币，当前浮盈超过28亿美元。",
            source="odaily",
            published_at=now - timedelta(hours=1),
        )
    )

    result = worker.run_once()

    assert result.failed == 0
    assert repository.get_task(query.id).status == "deduped"
    assert len(ai_client.prompts) == 1
    assert "514025" in ai_client.prompts[0]
    assert "29558" not in ai_client.prompts[0]


def test_search_reviews_medium_similarity_when_new_fact_is_fund_wallets(
    tmp_path: Path,
    monkeypatch,
) -> None:
    now = datetime.now(UTC)
    database_path = tmp_path / "odaily.sqlite"
    repository = SQLiteXProcessingRepository(database_path)
    query = TaskRecord(
        id=731763,
        source="x",
        source_item_id="2103290298638159941",
        source_url="https://x.com/EmberCN/status/2103290298638159941",
        title="Bitget 风险保护基金由 5500 枚 BTC 构成，分布在三个钱包",
        content="Bitget 价值 4.64 亿美元的风险保护基金由 5500 枚 BTC 构成，位于三个钱包。",
        published_at=now,
        status="judged",
    )
    _seed_task(database_path, query)
    monkeypatch.setattr(
        "packages.x_processing.worker._search_cache_path_for_repository",
        lambda _repository: tmp_path / "searcher.sqlite",
    )
    ai_client = StrategyDuplicateAI()
    worker = XProcessingWorker(
        stage="search",
        repository=repository,
        settings=XProcessingSettings(search_batch_ai_review_threshold=0.60),
        search_embedding_service=FakeEmbeddingService(
            {("odaily_reference", "520198"): _vector(0.80)}
        ),
        search_ai_client=ai_client,
    )
    cache = worker._search_cache()
    assert cache is not None
    reference = SearchDocument(
        doc_type="odaily_reference",
        doc_id="520198",
        title="Bitget：部分热钱包发生异常转账，初步涉及约3.516亿美元",
        content="Bitget 被盗约 3.516 亿美元，相关损失在超过 4.64 亿美元的用户保护基金覆盖范围内。",
        source="odaily",
        published_at=now - timedelta(hours=2),
    )
    cache.upsert_document(reference)

    result = worker.run_once()

    assert result.message == f"processed task {query.id}", result
    assert result.failed == 0
    assert repository.get_task(query.id).status == "deduped"
    search_result = repository.get_pipeline(query.id).search_result
    assert search_result["is_duplicate"] is False
    assert search_result["reviewed_by_ai"] is True
    assert len(ai_client.prompts) == 1
    assert "钱包地址" in ai_client.prompts[0]
    assert "520198" in ai_client.prompts[0]

    single_prompt = build_ai_review_prompt(
        query=SearchDocument(
            doc_type="editor_plugin_query",
            doc_id="query",
            title=query.title,
            content=query.content,
            source="x",
        ),
        match=SearchMatch(document=reference, similarity=0.80),
    )
    assert "钱包地址" in single_prompt


def test_search_ai_reviews_very_high_similarity_instead_of_directly_blocking(
    tmp_path: Path,
    monkeypatch,
) -> None:
    now = datetime.now(UTC)
    database_path = tmp_path / "odaily.sqlite"
    repository = SQLiteXProcessingRepository(database_path)
    query = TaskRecord(
        id=731764,
        source="x",
        source_item_id="2103290298638159942",
        source_url="https://x.com/EmberCN/status/2103290298638159942",
        title="Bitget 风险保护基金由 5500 枚 BTC 构成",
        content="Bitget 风险保护基金由 5500 枚 BTC 构成。",
        published_at=now,
        status="judged",
    )
    _seed_task(database_path, query)
    monkeypatch.setattr(
        "packages.x_processing.worker._search_cache_path_for_repository",
        lambda _repository: tmp_path / "searcher.sqlite",
    )
    ai_client = StrategyDuplicateAI()
    worker = XProcessingWorker(
        stage="search",
        repository=repository,
        settings=XProcessingSettings(search_batch_ai_review_threshold=0.60),
        search_embedding_service=FakeEmbeddingService(
            {("odaily_reference", "520198"): _vector(0.90)}
        ),
        search_ai_client=ai_client,
    )
    cache = worker._search_cache()
    assert cache is not None
    cache.upsert_document(
        SearchDocument(
            doc_type="odaily_reference",
            doc_id="520198",
            title="Bitget：部分热钱包发生异常转账",
            content="Bitget 热钱包发生异常转账。",
            source="odaily",
            published_at=now - timedelta(hours=2),
        )
    )

    result = worker.run_once()

    assert result.failed == 0
    assert repository.get_task(query.id).status == "deduped"
    assert len(ai_client.prompts) == 1
    search_result = repository.get_pipeline(query.id).search_result
    assert search_result["decision"] == "new_event"


def test_search_allows_same_event_update_with_explicit_new_facts_at_high_similarity(
    tmp_path: Path,
    monkeypatch,
) -> None:
    now = datetime.now(UTC)
    database_path = tmp_path / "odaily.sqlite"
    repository = SQLiteXProcessingRepository(database_path)
    query = TaskRecord(
        id=731765,
        source="x",
        source_item_id="bb-731765",
        source_url="https://www.theblockbeats.info/flash/731765",
        title="Justin Sun要求WLFI支付逾26万美元制裁费用，并确定听证日期",
        content="Justin Sun要求WLFI支付逾26万美元制裁费用，法院已确定于11月18日举行听证。",
        published_at=now,
        status="judged",
    )
    _seed_task(database_path, query)
    monkeypatch.setattr(
        "packages.x_processing.worker._search_cache_path_for_repository",
        lambda _repository: tmp_path / "searcher.sqlite",
    )

    class UpdateAI:
        def __init__(self) -> None:
            self.prompts: list[str] = []

        def generate_text(self, **kwargs: object) -> str:
            self.prompts.append(str(kwargs["prompt"]))
            return json.dumps(
                {
                    "decision": "same_event_update",
                    "target_type": "odaily_published",
                    "target_id": "520199",
                    "new_facts": ["制裁费用逾26万美元", "听证日期确定为11月18日"],
                    "reason": "same_event_new_facts",
                },
                ensure_ascii=False,
            )

    ai_client = UpdateAI()
    worker = XProcessingWorker(
        stage="search",
        repository=repository,
        settings=XProcessingSettings(search_batch_ai_review_threshold=0.60),
        search_embedding_service=FakeEmbeddingService(
            {("odaily_reference", "520199"): _vector(0.93)}
        ),
        search_ai_client=ai_client,
    )
    cache = worker._search_cache()
    assert cache is not None
    cache.upsert_document(
        SearchDocument(
            doc_type="odaily_reference",
            doc_id="520199",
            title="Justin Sun要求WLFI支付制裁费用",
            content="Justin Sun要求WLFI承担制裁费用，法院正在安排相关诉讼程序。",
            source="odaily",
            published_at=now - timedelta(hours=1),
        )
    )

    result = worker.run_once()

    assert result.failed == 0
    assert repository.get_task(query.id).status == "deduped"
    search_result = repository.get_pipeline(query.id).search_result
    assert search_result["decision"] == "same_event_update"
    assert search_result["new_facts"] == ["制裁费用逾26万美元", "听证日期确定为11月18日"]
    assert search_result["update_target"]["target_id"] == "520199"
    assert search_result["update_target"]["content"] == "Justin Sun要求WLFI承担制裁费用，法院正在安排相关诉讼程序。"
    assert "same_event_update" in ai_client.prompts[0] or "制裁费用" in ai_client.prompts[0]


def test_search_duplicate_classification_requires_no_new_facts() -> None:
    from packages.x_processing.searcher import SearchDocument, SearchMatch

    query = SearchDocument(
        doc_type="task",
        doc_id="query",
        title="Justin Sun要求WLFI支付制裁费用",
        content="Justin Sun要求WLFI支付制裁费用。",
        source="blockbeats",
    )
    match = SearchMatch(
        document=SearchDocument(
            doc_type="odaily_reference",
            doc_id="520199",
            title="Justin Sun要求WLFI支付制裁费用",
            content="Justin Sun要求WLFI支付制裁费用。",
            source="odaily",
        ),
        similarity=0.95,
    )

    class DuplicateAI:
        def generate_text(self, **kwargs: object) -> str:
            return json.dumps(
                {
                    "decision": "duplicate",
                    "target_type": "odaily_published",
                    "target_id": "520199",
                    "new_facts": [],
                    "reason": "same_event_no_new_facts",
                }
            )

    worker = object.__new__(XProcessingWorker)
    worker.settings = XProcessingSettings(search_batch_ai_review_threshold=0.60)
    worker.search_ai_client = DuplicateAI()
    worker._record_attempt_context = lambda **_kwargs: None
    worker._record_attempt_response = lambda _output: None

    decision = worker._decide_matches(query=query, matches=[(match, "odaily_published")])

    assert decision is not None
    assert decision.decision == "duplicate"
    assert decision.is_duplicate is True
    assert decision.new_facts == []


def test_writer_prompt_receives_same_event_update_facts_and_prior_copy() -> None:
    task = TaskRecord(
        id=731766,
        source="blockbeats",
        source_item_id="bb-731766",
        source_url="https://www.theblockbeats.info/flash/731766",
        title="Justin Sun要求WLFI支付制裁费用",
        content="法院确定于11月18日举行听证。",
        status="deduped",
    )
    prompt = build_structured_writer_prompt(
        task=task,
        prompt=PromptTemplateVersion(
            id=1,
            template_key="mainstream_media_writer",
            version_number=1,
            content="撰写快讯。",
        ),
        known_subjects=[],
        search_result={
            "decision": "same_event_update",
            "new_facts": ["听证日期确定为11月18日"],
            "update_target": {
                "title": "Justin Sun要求WLFI承担制裁费用",
                "content": "Justin Sun要求WLFI承担相关制裁费用。",
            },
        },
    )

    assert "听证日期确定为11月18日" in prompt
    assert "Justin Sun要求WLFI承担相关制裁费用。" in prompt
    assert "本次稿件应以当前材料为准" in prompt


def test_search_cache_and_embedding_service_batch_lookup_and_dedup(tmp_path: Path) -> None:
    from packages.x_processing.searcher import CachedEmbeddingService, SearchCache, content_hash, document_cache_key

    cache = SearchCache(tmp_path / "searcher.sqlite")
    docs = [
        SearchDocument(doc_type="odaily_reference", doc_id=f"ref-{i}", title=f"Title {i}", content=f"Body {i}", source="odaily")
        for i in range(5)
    ]
    pre_cached_key = document_cache_key(docs[0])
    pre_cached_hash = content_hash(docs[0].embedding_text)
    cache.set_embeddings([(pre_cached_key, "test-emb", pre_cached_hash, [1.0, 0.0])])

    embed_calls: list[list[str]] = []
    get_batch_calls: list[int] = []
    set_batch_calls: list[int] = []

    orig_get_embeddings = cache.get_embeddings
    orig_set_embeddings = cache.set_embeddings

    def spy_get_embeddings(items):
        get_batch_calls.append(len(items))
        return orig_get_embeddings(items)

    def spy_set_embeddings(items):
        set_batch_calls.append(len(items))
        return orig_set_embeddings(items)

    def fail_single_get(**_kwargs):
        raise AssertionError("batch get_embeddings should be used instead of per-doc get_embedding")

    def fail_single_set(**_kwargs):
        raise AssertionError("batch set_embeddings should be used instead of per-doc set_embedding")

    def fail_upsert(_docs):
        raise AssertionError("embed_documents should not rewrite x_search_documents")

    cache.get_embeddings = spy_get_embeddings  # type: ignore[method-assign]
    cache.set_embeddings = spy_set_embeddings  # type: ignore[method-assign]
    cache.get_embedding = fail_single_get  # type: ignore[method-assign]
    cache.set_embedding = fail_single_set  # type: ignore[method-assign]
    cache.upsert_documents = fail_upsert  # type: ignore[method-assign]

    class FakeClient:
        model = "test-emb"

        def embed(self, texts: list[str]) -> list[list[float]]:
            embed_calls.append(list(texts))
            return [[0.5, float(idx + 1)] for idx, _ in enumerate(texts)]

    service = CachedEmbeddingService(client=FakeClient(), cache=cache)
    # Include a duplicate doc to verify deduplication of missing embeddings and preservation of output length.
    input_docs = [docs[0], docs[1], docs[1], docs[2]]
    embedded = service.embed_documents(input_docs)

    assert [doc.doc_id for doc, _vec in embedded] == ["ref-0", "ref-1", "ref-1", "ref-2"]
    assert embedded[0][1] == [1.0, 0.0]
    assert embedded[1][1] == embedded[2][1]
    assert get_batch_calls == [4]
    assert set_batch_calls == [2]
    assert len(embed_calls) == 1
    assert len(embed_calls[0]) == 2
    assert orig_get_embeddings(
        [(document_cache_key(docs[2]), "test-emb", content_hash(docs[2].embedding_text))]
    )[(document_cache_key(docs[2]), "test-emb", content_hash(docs[2].embedding_text))] == embedded[3][1]


def test_resolve_writer_reasoning_effort_overrides_media_sources(monkeypatch) -> None:
    from packages.common.config import XProcessingSettings, load_x_processing_settings
    from packages.x_processing.models import (
        AI_SOURCE,
        HYPERLIQUID_SOURCE,
        MAINSTREAM_MEDIA_SOURCE,
        NON_MAINSTREAM_MEDIA_SOURCE,
    )
    from packages.x_processing.worker import resolve_writer_reasoning_effort

    def make_task(source: str) -> TaskRecord:
        return TaskRecord(
            id=1,
            source=source,
            source_item_id=f"{source}-1",
            source_url="https://example.test/item",
            title="Title",
            content="Body",
            status="deduped",
        )

    settings = XProcessingSettings(
        writer_reasoning_effort="max",
        media_writer_reasoning_effort="high",
        hyperliquid_writer_reasoning_effort="high",
    )
    assert resolve_writer_reasoning_effort(make_task(NON_MAINSTREAM_MEDIA_SOURCE), settings) == "high"
    assert resolve_writer_reasoning_effort(make_task(AI_SOURCE), settings) == "high"
    assert resolve_writer_reasoning_effort(make_task(MAINSTREAM_MEDIA_SOURCE), settings) == "high"
    assert resolve_writer_reasoning_effort(make_task("x"), settings) == "max"
    assert resolve_writer_reasoning_effort(make_task("blockbeats"), settings) == "max"
    assert resolve_writer_reasoning_effort(make_task(HYPERLIQUID_SOURCE), settings) == "high"

    inherited = XProcessingSettings(writer_reasoning_effort="max", media_writer_reasoning_effort=None)
    assert resolve_writer_reasoning_effort(make_task(NON_MAINSTREAM_MEDIA_SOURCE), inherited) == "max"

    monkeypatch.setenv("X_PROCESS_WRITER_REASONING_EFFORT", "max")
    monkeypatch.delenv("X_PROCESS_MEDIA_WRITER_REASONING_EFFORT", raising=False)
    assert load_x_processing_settings().media_writer_reasoning_effort is None

    monkeypatch.setenv("X_PROCESS_MEDIA_WRITER_REASONING_EFFORT", " high ")
    assert load_x_processing_settings().media_writer_reasoning_effort == "high"
