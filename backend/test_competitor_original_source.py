from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from packages.common.config import CompetitorMonitorSettings, XProcessingSettings
from packages.common.source_exclusions import SourceExclusionMatcher, SourceExclusionRuleGroup
from packages.common.urls import canonicalize_event_identity_url, canonicalize_source_url, extract_x_status_ref
from packages.competitor_monitor.fetchers import NewsflashItem
from packages.competitor_monitor.original_source import (
    CompetitorOriginalSourceResolver,
    classify_original_source_url,
    match_supported_media_site,
)
from packages.competitor_monitor.sqlite_repository import SQLiteCompetitorMonitorRepository
from packages.competitor_monitor.worker import CompetitorMonitorWorker
from packages.non_mainstream_media.models import ParsedArticle
from packages.x_capture.models import CaptureRecord, XCaptureAccount
from packages.x_processing.models import TaskRecord
from packages.x_processing.searcher import SearchDocument, exact_url_duplicate_decision
from packages.x_processing.sqlite_repository import SQLiteXProcessingRepository
from packages.x_processing.worker import XProcessingWorker, should_omit_publish_source_url


def test_canonical_url_and_identity_eligibility() -> None:
    # X/Twitter normalization collapses domain, mobile prefix, username, photo suffix, and tracking query.
    a = canonicalize_event_identity_url("https://twitter.com/PlatON_Network/status/2137060131942875578?s=20&t=abc")
    b = canonicalize_event_identity_url("http://mobile.x.com/i/web/status/2137060131942875578/photo/1")
    assert a == b == "https://x.com/i/status/2137060131942875578"
    assert extract_x_status_ref("https://x.com/i/web/status/123456") == ("i", "123456")
    assert extract_x_status_ref("https://x.com/VitalikButerin") is None

    # Semantic query params are preserved while tracking params are removed.
    assert canonicalize_source_url("http://www.example.com/news.php/?id=1&utm_source=x") == "https://example.com/news.php?id=1"
    assert canonicalize_source_url("https://example.com/news.php?id=2") == "https://example.com/news.php?id=2"
    assert canonicalize_event_identity_url("https://example.com/news.php?id=1") != canonicalize_event_identity_url("https://example.com/news.php?id=2")

    # Mutable dashboards, profiles, bot invites, explorers, root pages, and internal domains are excluded.
    for ineligible in (
        "https://defillama.com/stablecoins/Solana",
        "https://hyperbot.network/trader/0xabc",
        "https://x.com/lookonchain",
        "https://t.me/gmgnaibot?start=i_HiQUsVtn",
        "https://etherscan.io/address/0x1234",
        "https://www.coindesk.com/",
        "https://www.coindesk.com/markets",
        "https://www.panewslab.com/zh/articles/01a2b628",
        "https://www.odaily.news/zh-CN/newsflash/551400",
        "https://www.theblockbeats.info/flash/123",
        "https://www.jinse.cn/lives/123.html",
    ):
        assert canonicalize_event_identity_url(ineligible) is None, ineligible

    # Specific immutable-ish posts/txs/editorial pages remain eligible.
    for eligible in (
        "https://t.me/some_channel/12345",
        "https://etherscan.io/tx/0xabc123",
        "https://defillama.com/blog/some-report",
        "https://www.coindesk.com/markets/2026/12/27/bitcoin-breaks-record",
        "https://bits.media/bitkoin-na-rossiyskikh-birzhakh-dorozhe-mirovogo-rynka/",
    ):
        assert canonicalize_event_identity_url(eligible) is not None, eligible


def test_supported_media_site_matching_group_a_b_and_excluding_group_c() -> None:
    assert match_supported_media_site("https://www.coindesk.com/policy/2026/12/27/test-story/")[0].site_key == "coindesk"
    assert match_supported_media_site("https://cointelegraph.com/news/bitcoin-etf-inflows")[0].site_key == "cointelegraph"
    assert match_supported_media_site("https://decrypt.co/312345/sample-crypto-article")[0].site_key == "decrypt"
    assert match_supported_media_site("https://news.bitcoin.com/sample-story/")[0].site_key == "news_bitcoin"
    assert match_supported_media_site("https://tether.io/news/tether-update/")[0].site_key == "tether_news"
    assert match_supported_media_site("https://a16zcrypto.com/posts/article/sample-post/")[0].site_key == "a16z_crypto_posts"
    assert match_supported_media_site("https://www.hk01.com/%E6%95%B8%E7%A2%BC%E7%94%9F%E6%B4%BB/60123456/sample")[0].site_key == "hk01_virtual_assets"
    assert match_supported_media_site("https://www.businessinsider.com/some-tech-story-2026-12")[0].site_key == "businessinsider_latest"
    assert match_supported_media_site("https://home.treasury.gov/news/press-releases/sb0001")[0].site_key == "treasury_press_releases"
    assert match_supported_media_site("https://www.prnewswire.com/apac/news-releases/sample-123.html")[0].site_key == "prnewswire_apac"
    assert match_supported_media_site("https://www.prnewswire.com/news-releases/sample-123.html")[0].site_key == "prnewswire_global"
    gnw_site, gnw_url = match_supported_media_site(
        "https://rss.globenewswire.com/news-release/2026/12/27/12345/0/en/sample-release.html"
    )
    assert gnw_site.site_key == "globenewswire"
    assert gnw_url == "https://www.globenewswire.com/news-release/2026/12/27/12345/0/en/sample-release.html"
    assert match_supported_media_site("https://www.thelec.net/news/articleView.html?idxno=12345")[0].site_key == "thelec_china"
    assert match_supported_media_site("https://www.etnews.com/202612270001")[0].site_key == "etnews_electronics"
    assert match_supported_media_site("https://zdnet.co.kr/view/?no=20261227123456")[0].site_key == "zdnet_korea_semiconductor"
    assert match_supported_media_site("https://www.ctee.com.tw/news/20261227700123-430704")[0].site_key == "ctee_semiconductor"
    assert match_supported_media_site("https://www.hankyung.com/article/202612271234i")[0].site_key == "hankyung_premium9"

    # AI source sites map to ai_source; crypto and mixed map to non_mainstream_media.
    assert classify_original_source_url("https://www.thelec.net/news/articleView.html?idxno=12345").task_source == "ai_source"
    assert classify_original_source_url("https://www.businessinsider.com/some-tech-story-2026-12").task_source == "non_mainstream_media"
    assert classify_original_source_url("https://www.coindesk.com/policy/2026/12/27/test-story/").task_source == "non_mainstream_media"

    # Group C (alert-only / proxy-dependent / unsupported) returns None -> fallback.
    for unsupported in (
        "https://www.theblock.co/post/123456/sample",
        "https://www.ft.com/content/12345",
        "https://www.wsj.com/articles/sample",
        "https://www.forbes.com/sites/digital-assets/2026/12/27/sample/",
        "https://www.bloomberg.com/news/articles/2026-12-27/sample",
        "https://fortune.com/crypto/2026/12/27/sample/",
        "https://www.businesswire.com/news/home/202612270001/en/sample",
        "https://cointelegraph.com/category/bitcoin",
        "https://cointelegraph.com/news",
        "https://tether.io/news/",
    ):
        assert match_supported_media_site(unsupported) is None, unsupported


class _FakeXClient:
    def __init__(self, details: dict[str, dict], *, record_text: str | None = None, error: Exception | None = None) -> None:
        self.details = details
        self.record_text = record_text
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def fetch_detail(self, username: str, tweet_id: str) -> dict:
        self.calls.append((username, tweet_id))
        if self.error is not None:
            raise self.error
        return dict(self.details.get(tweet_id, {}))

    def collect_context_chain(self, *args, **kwargs):
        return [], "complete", None

    def build_record(self, username: str, candidate, *, detail=None, **kwargs) -> CaptureRecord:
        text = self.record_text if self.record_text is not None else candidate.text
        created = detail.get("created_at") if detail else candidate.created_at_raw
        return CaptureRecord(
            platform="x",
            tweet_id=candidate.tweet_id,
            author_username=candidate.author_username,
            author_display_name=candidate.author_display_name,
            url=f"https://x.com/{candidate.author_username}/status/{candidate.tweet_id}",
            text=text,
            created_at=created,
            reply_count=0,
            retweet_count=0,
            like_count=0,
            bookmark_count=0,
            view_count=0,
            media_urls=[],
            metadata={"detail_fetched": True},
            raw_payload={"detail": detail or {}},
        )


def test_original_source_resolver_x_upgrade_expiry_fallback_and_exclusion() -> None:
    now = datetime.now(UTC)
    fresh_iso = (now - timedelta(minutes=2)).isoformat()
    stale_iso = (now - timedelta(minutes=45)).isoformat()
    competitor = NewsflashItem(
        source="panews",
        source_item_id="pa-1",
        title="竞品改写标题",
        content="竞品改写正文。",
        source_url="https://twitter.com/PlatON_Network/status/2137060131942875578?s=20",
        published_at=(now - timedelta(minutes=1)).isoformat(),
    )

    # 1. Fresh X tweet upgrades to source='x' and picks up configured write_name/is_ai_source.
    account = XCaptureAccount(
        id=7,
        username="PlatON_Network",
        username_lower="platon_network",
        write_name="PlatON 官方",
        is_ai_source=False,
    )
    resolver = CompetitorOriginalSourceResolver(
        timeout_seconds=5.0,
        freshness_window_seconds=1200,
        x_client=_FakeXClient(
            {
                "2137060131942875578": {
                    "id": "2137060131942875578",
                    "author": {"screen_name": "PlatON_Network", "name": "PlatON"},
                    "text": "Original post content about mainnet recovery.",
                    "created_at": fresh_iso,
                }
            }
        ),
        x_account_lookup=lambda username: account if username.lower() == "platon_network" else None,
    )
    res = resolver.resolve(competitor, reference_time=now)
    assert res.status == "upgraded"
    assert res.item is not None
    assert res.item.source == "x"
    assert res.item.source_item_id == "2137060131942875578"
    assert res.item.content == "Original post content about mainnet recovery."
    assert res.item.metadata["effective_author_name"] == "PlatON 官方"
    assert res.item.metadata["source_kind"] == "x"
    assert res.item.metadata["discovered_via_competitor"]["source"] == "panews"

    # 2. Original tweet older than freshness window -> expired/discard (NO fallback).
    stale_resolver = CompetitorOriginalSourceResolver(
        timeout_seconds=5.0,
        freshness_window_seconds=1200,
        x_client=_FakeXClient(
            {
                "2137060131942875578": {
                    "id": "2137060131942875578",
                    "author": {"screen_name": "PlatON_Network", "name": "PlatON"},
                    "text": "Old original tweet.",
                    "created_at": stale_iso,
                }
            }
        ),
        x_account_lookup=lambda _: None,
    )
    stale_res = stale_resolver.resolve(competitor, reference_time=now)
    assert stale_res.status == "expired"
    assert stale_res.item is None

    # 3. Fetch error -> fallback to competitor rewrite (keeping original source_url).
    fail_resolver = CompetitorOriginalSourceResolver(
        timeout_seconds=5.0,
        freshness_window_seconds=1200,
        x_client=_FakeXClient({}, error=RuntimeError("fxtwitter timeout")),
        x_account_lookup=lambda _: None,
    )
    fail_res = fail_resolver.resolve(competitor, reference_time=now)
    assert fail_res.status == "fallback"
    assert fail_res.item is competitor

    # 4. Target-path exclusion rule drops upgraded X post.
    class _FakeExclusionRepo:
        def list_enabled_rule_groups(self):
            return [
                SourceExclusionRuleGroup(
                    rule_key="block_x_term",
                    name="block_x_term",
                    description="test exclusion",
                    enabled=True,
                    scopes=("x",),
                    terms=("mainnet recovery",),
                    match_target="title",
                )
            ]

    matcher = SourceExclusionMatcher(_FakeExclusionRepo())
    excl_resolver = CompetitorOriginalSourceResolver(
        timeout_seconds=5.0,
        freshness_window_seconds=1200,
        exclusion_matcher=matcher,
        x_client=_FakeXClient(
            {
                "2137060131942875578": {
                    "id": "2137060131942875578",
                    "author": {"screen_name": "PlatON_Network", "name": "PlatON"},
                    "text": "Original post content about mainnet recovery.",
                    "created_at": fresh_iso,
                }
            }
        ),
        x_account_lookup=lambda _: None,
    )
    assert excl_resolver.resolve(competitor, reference_time=now).status == "excluded"


def test_competitor_worker_upgrades_tasks_and_keeps_events_as_competitor(tmp_path: Path, monkeypatch) -> None:
    now = datetime.now(UTC)
    db_path = tmp_path / "odaily.sqlite"
    repo = SQLiteCompetitorMonitorRepository(db_path)
    monkeypatch.setattr(
        "packages.competitor_monitor.worker._search_cache_path_for_repository",
        lambda _: tmp_path / "searcher.sqlite",
    )

    # Seed one CoinDesk article and one shared X tweet referenced by both BlockBeats and PANews.
    shared_x = "https://x.com/lookonchain/status/999000111222"
    coindesk_url = "https://www.coindesk.com/markets/2026/12/27/btc-surge"
    items = [
        NewsflashItem(
            source="blockbeats",
            source_item_id="bb-1",
            title="律动快讯",
            content="律动正文",
            source_url=shared_x,
            published_at=now.isoformat(),
        ),
        NewsflashItem(
            source="panews",
            source_item_id="pa-1",
            title="PANews快讯",
            content="PANews正文",
            source_url=shared_x + "?s=20",
            published_at=(now + timedelta(seconds=10)).isoformat(),
        ),
        NewsflashItem(
            source="jinse",
            source_item_id="js-1",
            title="金色财经快讯",
            content="金色正文",
            source_url=coindesk_url,
            published_at=now.isoformat(),
        ),
    ]
    fake_x = _FakeXClient(
        {
            "999000111222": {
                "id": "999000111222",
                "author": {"screen_name": "lookonchain", "name": "Lookonchain"},
                "text": "A whale withdrew 1000 BTC from Binance.",
                "created_at": now.isoformat(),
            }
        }
    )

    def fake_media_fetcher(site, page, **kwargs):
        return ParsedArticle(
            source_item_id=page.source_item_id,
            canonical_url=coindesk_url,
            title="BTC surges to fresh high",
            content="Bitcoin climbed sharply after ETF inflows accelerated across US venues.",
            published_at=now,
            content_format="coindesk_article",
        )

    resolver = CompetitorOriginalSourceResolver(
        timeout_seconds=5.0,
        freshness_window_seconds=1200,
        x_client=fake_x,
        x_account_lookup=lambda _: None,
        media_article_fetcher=fake_media_fetcher,
    )
    worker = CompetitorMonitorWorker(
        repository=repo,
        settings=CompetitorMonitorSettings(processing_freshness_window_seconds=1200),
        original_source_resolver=resolver,
    )
    monkeypatch.setattr(worker, "_assign_events", lambda event_items: {i.source_item_id for i in event_items})
    monkeypatch.setattr(worker, "_fetch_blockbeats_items", lambda: [items[0]])
    monkeypatch.setattr(worker, "_fetch_panews_items", lambda: [items[1]])
    monkeypatch.setattr("packages.competitor_monitor.worker.fetch_jinse", lambda **_: [items[2]])
    monkeypatch.setattr("packages.competitor_monitor.worker.fetch_odaily", lambda **_: [])

    result = worker.run_once()
    assert result.task_inserted == 2
    assert len(fake_x.calls) == 1  # shared X tweet fetched only once in the same round

    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT source, source_item_id, source_url, metadata FROM tasks ORDER BY id").fetchall()
    assert [(r[0], r[1]) for r in rows] == [
        ("x", "999000111222"),
        ("non_mainstream_media", coindesk_url),
    ]
    assert json.loads(rows[0][3])["source_kind"] == "x"
    assert json.loads(rows[1][3])["source_kind"] == "non_mainstream_media"


def test_should_omit_publish_source_url_allows_panews_external_only() -> None:
    def make_task(source: str, source_url: str | None) -> TaskRecord:
        return TaskRecord(id=1, source=source, source_item_id="id", source_url=source_url, title="t", content="c")

    assert should_omit_publish_source_url(make_task("panews", "https://x.com/foo/status/123")) is False
    assert should_omit_publish_source_url(make_task("panews", "https://bits.media/story")) is False
    assert should_omit_publish_source_url(make_task("panews", "https://www.panewslab.com/zh/articles/01a2")) is True
    assert should_omit_publish_source_url(make_task("blockbeats", "https://www.theblockbeats.info/flash/1")) is True
    assert should_omit_publish_source_url(make_task("jinse", "https://www.jinse.cn/lives/1.html")) is True
    assert should_omit_publish_source_url(make_task("jin10", "https://example.com/a")) is True


def test_search_exact_url_blocks_inflight_duplicate_without_embedding_or_ai(tmp_path: Path, monkeypatch) -> None:
    now = datetime.now(UTC)
    db = tmp_path / "odaily.sqlite"
    repo = SQLiteXProcessingRepository(db)
    monkeypatch.setattr(
        "packages.x_processing.worker._search_cache_path_for_repository",
        lambda _: tmp_path / "searcher.sqlite",
    )

    class FailIfCalledEmbedding:
        cache = None

        def embed_one(self, **kwargs):
            raise AssertionError("embedding must be skipped on exact URL duplicate")

        def embed_documents(self, docs):
            raise AssertionError("embedding must be skipped on exact URL duplicate")

    class FailIfCalledAI:
        def generate_text(self, **kwargs):
            raise AssertionError("AI review must be skipped on exact URL duplicate")

    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO search_event_candidates(id, status, title, content, content_hash, metadata, expires_at) "
            "VALUES (55, 'active', '第一条正在写', '正文一', 'h55', '{}', ?)",
            ((now + timedelta(hours=1)).isoformat(),),
        )
        conn.execute(
            "INSERT INTO tasks(id, source, source_item_id, source_url, title, content, published_at, raw_payload, metadata, status) "
            "VALUES (501, 'panews', 'pa-2', 'https://twitter.com/PlatON_Network/status/2137060131942875578?s=20', "
            "'竞品第二条不同标题', '完全不同的改写正文', ?, '{}', '{}', 'pending')",
            (now.isoformat(),),
        )
        conn.commit()

    worker = XProcessingWorker(
        stage="search",
        repository=repo,
        settings=XProcessingSettings(),
        search_embedding_service=FailIfCalledEmbedding(),
        search_ai_client=FailIfCalledAI(),
    )
    cache = worker._search_cache()
    assert cache is not None
    cache.upsert_document(
        SearchDocument(
            doc_type="candidate",
            doc_id="55",
            title="第一条正在写",
            content="正文一",
            source="candidate",
            source_url="https://x.com/PlatON_Network/status/2137060131942875578",
            task_id=500,
            candidate_id=55,
            status="active",
            created_at=now,
            updated_at=now,
            expires_at=now + timedelta(hours=2),
        )
    )

    result = worker.run_once()
    assert result.failed == 0
    assert repo.get_task(501).status == "duplicate"
    search_result = repo.get_pipeline(501).search_result
    assert search_result["match_method"] == "source_url_exact"
    assert search_result["exact_url_matched"] is True
    assert search_result["duplicate_target_type"] == "inflight_candidate"
    assert search_result["candidate_id"] == 55


def test_exact_url_duplicate_ignores_title_and_mutable_urls() -> None:
    query = SearchDocument(
        doc_type="task",
        doc_id="1",
        title="完全相同的标题",
        content="正文",
        source="panews",
        source_url="https://defillama.com/stablecoins/Solana",
    )
    other = SearchDocument(
        doc_type="candidate",
        doc_id="2",
        title="完全相同的标题",
        content="正文",
        source="candidate",
        source_url="https://defillama.com/stablecoins/Solana",
        candidate_id=2,
    )
    assert exact_url_duplicate_decision(query=query, documents_by_type={"inflight_candidate": [other]}) is None
