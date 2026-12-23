from __future__ import annotations

import json
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.equity_jury.client import score_remote
from packages.equity_jury.matcher import EquityAliasMatcher
from packages.equity_jury.runtime import compose_jury_verdict
from packages.equity_jury.server import _Handler


def test_matcher_loads_146_companies_and_filters_spam() -> None:
    matcher = EquityAliasMatcher.from_file()
    assert matcher.company_count == 146

    spam = matcher.match(
        "BILL Stock Alert: Halper Sadeh LLC is Investigating Whether BILL Holdings is Obtaining a Fair Price"
    )
    assert spam.is_spam is True
    assert spam.matched is False

    hit_mrk = matcher.match(
        "Merck and Moderna Announce Phase 2 INTerpath-005 Trial Results",
        "Evaluating intismeran autogene plus KEYTRUDA.",
    )
    assert hit_mrk.matched is True
    assert "MRK" in hit_mrk.matched_tickers
    assert "MRNA" in hit_mrk.matched_tickers

    hit_brand = matcher.match("Hims & Hers Adds Novo's Glemway Following FDA Approval")
    assert "HIMS" in hit_brand.matched_tickers
    assert "NVO" in hit_brand.matched_tickers

    # Ensure generic word "strategy" does not falsely trigger MSTR
    no_mstr = matcher.match("Taimei Technology Unveils AI-Driven Drug Development Strategy")
    assert "MSTR" not in no_mstr.matched_tickers


def test_matcher_avoids_apple_fruit_and_lowercase_common_words() -> None:
    matcher = EquityAliasMatcher.from_file()

    # Exact regression from production task #1231864
    prod_apple_fruit = matcher.match(
        'Xinhua Silk Road: Apples in ethnic county in SW China bear "golds" for farmers amid green development',
        "By prioritizing the apple industry to bolster the local economy, an ethnic county in Guizhou Province... apple orchards now stretch across the hills.",
    )
    assert prod_apple_fruit.matched is False
    assert "AAPL" not in prod_apple_fruit.matched_tickers

    # Title-case agricultural phrases must not match AAPL
    title_orchard = matcher.match("Local Apple Orchards Celebrate Record Apple Harvest")
    assert "AAPL" not in title_orchard.matched_tickers

    # Real Apple Inc. headlines still match AAPL
    assert "AAPL" in matcher.match("Apple Announces Record Quarterly Revenue").matched_tickers
    assert "AAPL" in matcher.match("Apple's iPhone 18 Launch Sets Sales Record").matched_tickers

    # Lowercase common nouns must not falsely trigger V, COHR, TEAM, ORCL, MSFT
    assert "V" not in matcher.match("New tourist visa rules take effect next month").matched_tickers
    assert "COHR" not in matcher.match("Company unveils coherent strategy for 2027").matched_tickers
    assert "TEAM" not in matcher.match("A confluence of factors drove commodity prices higher").matched_tickers
    assert "ORCL" not in matcher.match("DeFi protocol upgrades decentralized price oracle").matched_tickers
    assert "MSFT" not in matcher.match("Open windows for ventilation during summer heat").matched_tickers

    # Capitalized company names still match
    assert "V" in matcher.match("Visa Inc. Expands Cross-Border Payments").matched_tickers
    assert "ORCL" in matcher.match("Oracle Reports Strong Cloud Growth").matched_tickers


def test_compose_jury_verdict_uses_fb_for_direction_only() -> None:
    verdict = compose_jury_verdict(
        {
            "fb": {"positive": 0.03, "negative": 0.73, "neutral": 0.24},
            "dr": {"positive": 0.99, "negative": 0.00, "neutral": 0.01},  # flipped direction
            "tw": {"positive": 0.19, "negative": 0.07, "neutral": 0.74},
        },
        weights={"fb": 0.40, "dr": 0.30, "tw": 0.30},
        threshold=0.75,
        vote_charge_cutoff=0.50,
        direction_juror="fb",
    )
    assert verdict["direction_hint"] == "negative"
    assert verdict["votes"] == 2
    assert verdict["passed"] is False  # 0.4*0.76 + 0.3*0.99 + 0.3*0.26 = 0.679
    assert abs(verdict["heat"] - 0.679) < 0.001

    high = compose_jury_verdict(
        {
            "fb": {"positive": 0.71, "negative": 0.04, "neutral": 0.25},
            "dr": {"positive": 0.99, "negative": 0.00, "neutral": 0.01},
            "tw": {"positive": 0.68, "negative": 0.02, "neutral": 0.30},
        },
        weights={"fb": 0.40, "dr": 0.30, "tw": 0.30},
        threshold=0.75,
        vote_charge_cutoff=0.50,
        direction_juror="fb",
    )
    assert high["passed"] is True
    assert high["votes"] == 3
    assert high["direction_hint"] == "positive"


class _FakeEngine:
    version = "equity-jury-v1"
    jurors = {"fb": None, "dr": None, "tw": None}
    weights = {"fb": 0.4, "dr": 0.3, "tw": 0.3}
    default_threshold = 0.75
    max_length = 256

    def health(self):
        return {"status": "ok", "version": self.version, "jurors": ["dr", "fb", "tw"]}

    def score(self, text: str, *, threshold: float | None = None):
        thr = self.default_threshold if threshold is None else threshold
        return {
            "model_version": self.version,
            "heat": 0.81,
            "passed": 0.81 >= thr,
            "threshold": thr,
            "votes": 3,
            "direction_hint": "positive",
            "jurors": {},
            "latency_ms": 1.2,
        }


def test_http_server_and_client_roundtrip() -> None:
    handler = type("FakeHandler", (_Handler,), {"engine": _FakeEngine()})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        res = score_remote(
            title="Test headline",
            content="Test body",
            url=f"http://127.0.0.1:{port}",
            timeout_seconds=2.0,
        )
        assert res is not None
        assert res["heat"] == 0.81
        assert res["passed"] is True
        assert res["direction_hint"] == "positive"
    finally:
        server.shutdown()
        server.server_close()


def test_write_flow_sequence_skips_judge_but_keeps_search_for_equity_jury() -> None:
    import pytest
    from types import SimpleNamespace

    pytest.importorskip("psycopg_pool")
    from packages.local_pipeline.processor import LocalPipelineProcessor

    proc = LocalPipelineProcessor.__new__(LocalPipelineProcessor)
    direct_task = SimpleNamespace(source="ai_source", metadata={"equity_jury_direct_publish": True})
    normal_task = SimpleNamespace(source="ai_source", metadata={})
    assert proc._write_flow_sequence(direct_task) == ["search", "write", "format_publish", "publish"]
    assert proc._write_flow_sequence(normal_task) == ["search", "judge_ai", "write", "format_publish", "publish"]


def test_complete_search_ready_marks_equity_jury_direct_publish_as_deduped() -> None:
    import pytest

    pytest.importorskip("psycopg_pool")
    from packages.x_processing.models import PipelineRecord, TaskRecord
    from packages.x_processing.repository import InMemoryXProcessingRepository

    repo = InMemoryXProcessingRepository()
    direct_task = TaskRecord(
        id=101,
        source="ai_source",
        source_item_id="https://example.com/nvda",
        source_url="https://example.com/nvda",
        title="NVIDIA Announces Next-Gen GPU",
        content="Body",
        metadata={"equity_jury_direct_publish": True},
        status="deduping",
    )
    normal_task = TaskRecord(
        id=102,
        source="ai_source",
        source_item_id="https://example.com/other",
        source_url="https://example.com/other",
        title="Other AI Release",
        content="Body",
        metadata={},
        status="deduping",
    )
    repo.add_task(direct_task)
    repo.add_task(normal_task)
    repo.pipelines[101] = PipelineRecord(task_id=101)
    repo.pipelines[102] = PipelineRecord(task_id=102)

    repo.complete_search_ready(101, candidate_id=1, result={"decision": "new_event"})
    repo.complete_search_ready(102, candidate_id=2, result={"decision": "new_event"})

    assert repo.tasks[101].status == "deduped"
    assert repo.tasks[102].status == "searched"

    claimed_write = repo.claim_task_by_id("write", task_id=101, worker_id="test-worker")
    assert claimed_write is not None
    assert claimed_write.id == 101
    assert claimed_write.status == "writing"

    assert repo.claim_task_by_id("write", task_id=102, worker_id="test-worker") is None


def test_write_newsflash_feed_forwards_equity_jury_heat() -> None:
    import pytest
    from datetime import UTC, datetime
    from types import SimpleNamespace

    pytest.importorskip("psycopg_pool")
    from packages.x_processing.worker import XProcessingWorker

    captured: list[dict[str, object]] = []
    worker = XProcessingWorker.__new__(XProcessingWorker)
    worker._hyperliquid_blocked = lambda _task: False
    worker.feed_writer = SimpleNamespace(upsert_newsflash=lambda **kwargs: captured.append(kwargs))

    task = SimpleNamespace(
        id=999,
        source="ai_source",
        source_item_id="https://example.com/pr",
        source_url="https://example.com/pr",
        title="Raw title",
        content="Raw body",
        metadata={"equity_jury": {"heat": 0.8712}},
    )
    pipeline = SimpleNamespace(
        final_title="Final title",
        final_content="Final body",
        news_type="ai_source",
        publisher_category=None,
        writer_feature_mode_enabled=True,
    )
    worker._write_newsflash_feed(
        task=task,
        pipeline=pipeline,
        status="auto_published",
        publisher_decision="auto_publish",
        publisher_reason_code="equity_jury_direct_publish",
        decided_at=datetime.now(UTC),
    )
    assert len(captured) == 1
    assert captured[0]["equity_jury_heat"] == 0.8712


def test_detect_equity_wire_spam_blocks_research_and_markets_and_law_firm_ads() -> None:
    from packages.equity_jury import detect_equity_wire_spam

    assert (
        detect_equity_wire_spam(
            url="https://www.globenewswire.com/news-release/2026/12/22/3426322/28124/en/green-tea.html",
            content="Market report body",
            site_key="globenewswire",
        )
        == "globenewswire_research_and_markets_org"
    )
    assert (
        detect_equity_wire_spam(
            url="https://www.tradingview.com/news/globenewswire:1234/",
            content='Dublin -- "Report" has been added to ResearchAndMarkets.com\'s offering.',
            site_key="globenewswire",
        )
        is not None
    )
    assert (
        detect_equity_wire_spam(
            url="https://www.globenewswire.com/news-release/2026/12/21/3425612/32716/en/now.html",
            content="Class action notice... Attorney Advertising. Prior results do not guarantee a similar outcome.",
            site_key="globenewswire",
        )
        is not None
    )
    assert (
        detect_equity_wire_spam(
            url="https://www.businesswire.com/news/home/20261221/en/",
            content="AMC Entertainment generated the highest four-day weekend revenue in 106 years.",
            site_key="business_wire",
        )
        is None
    )


def test_strip_wire_boilerplate_preserves_early_deal_terms_and_cuts_tail() -> None:
    import pytest

    pytest.importorskip("psycopg_pool")
    from packages.x_processing.worker import strip_wire_boilerplate

    lead = "Amgen and Souffle announced a broad strategic collaboration. " * 10
    deal = "Souffle will receive $100 million upfront and up to $1.5 billion in milestones. "
    tail = "About Amgen Amgen discovers and develops medicines worldwide. Forward-Looking Statements apply."
    full = f"{lead}{deal}{tail}"
    stripped = strip_wire_boilerplate(full)
    assert "$100 million upfront" in stripped
    assert "$1.5 billion in milestones" in stripped
    assert "About Amgen" not in stripped
    assert "Forward-Looking Statements" not in stripped


def test_equity_fast_writer_runs_without_news_type_and_uses_two_field_schema() -> None:
    import pytest
    from types import SimpleNamespace

    pytest.importorskip("psycopg_pool")
    from packages.common.config import XProcessingSettings
    from packages.x_processing.models import PipelineRecord, PromptTemplateVersion, TaskRecord
    from packages.x_processing.title_trace import EQUITY_FAST_WRITER_JSON_SCHEMA
    from packages.x_processing.worker import XProcessingWorker

    captured: dict[str, object] = {}

    class _FakeRepo:
        def get_pipeline(self, _task_id: int) -> PipelineRecord:
            return PipelineRecord(task_id=501, news_type=None, search_result={"decision": "new_event"})

        def complete_write(self, task_id: int, **kwargs: object) -> None:
            captured["task_id"] = task_id
            captured.update(kwargs)

    class _FakeAI:
        def generate_text(self, **kwargs: object) -> str:
            captured["ai_kwargs"] = kwargs
            return json.dumps(
                {"title": "AMC创106年最高四日周末营收", "content": "AMC宣布四日周末总营收创106年新高，观影超900万人次。"},
                ensure_ascii=False,
            )

    worker = XProcessingWorker.__new__(XProcessingWorker)
    worker.repository = _FakeRepo()
    worker.settings = XProcessingSettings(
        database_url="postgresql://unused",
        writer_model="odaily-deepseek-auditor",
        writer_reasoning_effort="max",
        mixed_source_writer_model="odaily-deepseek-fast",
        mixed_source_writer_reasoning_effort="none",
        writer_fallback_model=None,
        writer_fallback_reasoning_effort=None,
    )
    worker._current_attempt_id = None
    worker._get_ai_client = lambda: _FakeAI()
    worker._get_prompt = lambda key: PromptTemplateVersion(
        id=13,
        template_key=key,
        version_number=13,
        content="Full template that should NOT be used for equity fast mode",
        feature_mode_enabled=True,
        feature_mode_text="Feature text",
    )
    worker._record_attempt_context = lambda **_kwargs: None
    worker._record_attempt_response = lambda _raw: None
    worker._event_tracking_cancelled = lambda _task_id: False
    worker._hyperliquid_blocked = lambda _task: False

    task = TaskRecord(
        id=501,
        source="ai_source",
        source_item_id="https://www.businesswire.com/news/home/1",
        source_url="https://www.businesswire.com/news/home/1",
        title="AMC Entertainment Generates Record Weekend Revenue",
        content=("AMC announced record four-day weekend revenue. " * 15) + " View source version on businesswire.com: https://www.businesswire.com/news/home/1 Contacts Ryan",
        metadata={"site_key": "business_wire", "origin_source_group": "mixed_source", "equity_jury_direct_publish": True},
        status="writing",
    )

    worker._run_write(task)

    ai_kwargs = captured["ai_kwargs"]
    assert ai_kwargs["model"] == "odaily-deepseek-fast"
    assert ai_kwargs["reasoning_effort"] == "none"
    assert ai_kwargs["text_format"] == EQUITY_FAST_WRITER_JSON_SCHEMA
    assert "View source version on businesswire.com" not in ai_kwargs["prompt"]
    assert "Full template that should NOT be used" not in ai_kwargs["prompt"]
    assert captured["task_id"] == 501
    assert captured["draft_title"] == "AMC创106年最高四日周末营收"
    assert captured["trace"]["mode"] == "equity_fast"
    assert captured["prompt"].template_key == "mainstream_media_writer"
    assert captured["prompt"].feature_mode_enabled is False


