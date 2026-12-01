from __future__ import annotations

from datetime import UTC, datetime

from packages.non_mainstream_media import (
    InMemoryNonMainstreamMediaRepository,
    NonMainstreamMediaWorker,
    get_site_registry,
)
from packages.non_mainstream_media import fetcher
from packages.non_mainstream_media.models import (
    DiscoveredPage,
    MixedClassificationResult,
    NonMainstreamMediaSettings,
    ParsedArticle,
)
from packages.non_mainstream_media.worker import source_interval_seconds


LIST_HTML = """
<div>
  <a class="newsreleaseconsolidatelink" href="/apac/news-releases/acme-crypto-update-302900001.html">
    <h3><small>29 Nov, 2026, 12:44 CST</small>ข่าวประชาสัมพันธ์ของเอซีมี</h3>
    <p>Summary with a new protocol launch.</p>
  </a>
  <a class="newsreleaseconsolidatelink" href="/apac/news-releases/acme-crypto-update-302900001.html?utm_source=feed">
    <h3><small>29 Nov, 2026, 12:44 CST</small>Duplicate entry</h3>
  </a>
  <a href="/apac/news-releases/category-list/">Category page</a>
</div>
"""

ARTICLE_HTML = """
<html><head>
  <link rel="canonical" href="https://www.prnewswire.com/apac/news-releases/acme-crypto-update-302900001.html">
  <script type="application/ld+json">
    {"@type":"NewsArticle","headline":"ข่าวประชาสัมพันธ์ของเอซีมี","datePublished":"2026-11-29T07:14:00Z",
     "description":"A verified release summary.","author":{"@type":"Person","name":"Press Desk"},
     "articleSection":"Blockchain","keywords":["Crypto","Protocol"]}
  </script>
</head><body>
  <main><div class="release-body"><h1>Acme crypto update</h1>
    <p>The company announced a new protocol launch.</p>
    <p>The launch is scheduled for December.</p>
  </div></main>
</body></html>
"""


def test_prnewswire_apac_is_registered_as_mixed_write_flow_at_shared_interval() -> None:
    site = get_site_registry()["prnewswire_apac"]

    assert site.display_name == "PR Newswire APAC"
    assert site.list_url == "https://www.prnewswire.com/apac/news-releases/news-releases-list/?pagesize=100"
    assert site.pipeline_mode == "write_flow"
    assert site.source_group == "mixed_source"
    assert source_interval_seconds(site, NonMainstreamMediaSettings()) == 60


def test_prnewswire_apac_list_parser_extracts_release_cards_and_deduplicates() -> None:
    pages = fetcher.discover_prnewswire_pages(LIST_HTML)

    assert len(pages) == 1
    assert pages[0].source_item_id.endswith("acme-crypto-update-302900001.html/")
    assert pages[0].detail_url == pages[0].source_item_id
    assert pages[0].title == "ข่าวประชาสัมพันธ์ของเอซีมี"
    assert pages[0].excerpt == "Summary with a new protocol launch."
    assert pages[0].published_at_raw == "29 Nov, 2026, 12:44 CST"


def test_prnewswire_article_parser_extracts_canonical_body_and_metadata() -> None:
    page_url = "https://www.prnewswire.com/apac/news-releases/acme-crypto-update-302900001.html/"
    article = fetcher.parse_prnewswire_article(
        ARTICLE_HTML,
        page_url=page_url,
        source_item_id=page_url,
    )

    assert article.title == "ข่าวประชาสัมพันธ์ของเอซีมี"
    assert article.canonical_url == "https://www.prnewswire.com/apac/news-releases/acme-crypto-update-302900001.html/"
    assert "The company announced a new protocol launch." in article.content
    assert article.published_at == datetime(2026, 11, 29, 7, 14, tzinfo=UTC)
    assert article.author_names == ["Press Desk"]
    assert article.categories == ["Blockchain"]
    assert article.tags == ["Crypto", "Protocol"]
    assert article.content_format == "prnewswire_article"


class RecordingPipelineClient:
    def __init__(self) -> None:
        self.jobs: list[dict[str, object]] = []

    def submit_job(self, **kwargs: object) -> None:
        self.jobs.append(kwargs)


class RoutingClassifier:
    model = "test-mixed-classifier"

    def __init__(self) -> None:
        self.targets = {
            "Crypto event": "crypto",
            "AI event": "ai",
            "General business": "discard",
        }
        self.calls: list[dict[str, object]] = []

    def classify_fulltext(self, **kwargs: object) -> MixedClassificationResult:
        self.calls.append(kwargs)
        title = str(kwargs["title"])
        return MixedClassificationResult(target=self.targets[title], reason="test route")


def test_prnewswire_fulltext_routes_crypto_and_ai_and_discards_other_topics(monkeypatch) -> None:
    site = get_site_registry()["prnewswire_apac"]
    repository = InMemoryNonMainstreamMediaRepository()
    repository.sync_sources([site])
    pipeline = RecordingPipelineClient()
    classifier = RoutingClassifier()
    worker = NonMainstreamMediaWorker(
        repository=repository,
        site_registry={site.site_key: site},
        pipeline_client=pipeline,
        mixed_classifier=classifier,
    )
    seed = DiscoveredPage(
        source_item_id="https://www.prnewswire.com/apac/news-releases/old-302900000.html/",
        detail_url="https://www.prnewswire.com/apac/news-releases/old-302900000.html/",
        title="Existing release",
    )
    pages = [seed]
    monkeypatch.setattr(
        "packages.non_mainstream_media.worker.fetch_discovered_pages",
        lambda *args, **kwargs: list(pages),
    )

    first_run = worker.process_source(repository.list_sources()[0])
    assert first_run.seeded_count == 1
    assert not pipeline.jobs

    crypto = DiscoveredPage(
        source_item_id="https://www.prnewswire.com/apac/news-releases/crypto-302900001.html/",
        detail_url="https://www.prnewswire.com/apac/news-releases/crypto-302900001.html/",
        title="Crypto event",
    )
    ai = DiscoveredPage(
        source_item_id="https://www.prnewswire.com/apac/news-releases/ai-302900002.html/",
        detail_url="https://www.prnewswire.com/apac/news-releases/ai-302900002.html/",
        title="AI event",
    )
    discard = DiscoveredPage(
        source_item_id="https://www.prnewswire.com/apac/news-releases/business-302900003.html/",
        detail_url="https://www.prnewswire.com/apac/news-releases/business-302900003.html/",
        title="General business",
    )
    pages[:] = [seed, crypto, ai, discard]

    def fake_fetch_article(_site, page, **_kwargs):
        return ParsedArticle(
            source_item_id=page.source_item_id,
            canonical_url=page.source_item_id,
            title=page.title or "",
            content=f"Full text for {page.title}",
            published_at=None,
        )

    monkeypatch.setattr("packages.non_mainstream_media.worker.fetch_article", fake_fetch_article)
    stats = worker.process_source(repository.list_sources()[0])

    assert stats.saved_count == 2
    assert stats.metadata["classified_crypto"] == 1
    assert stats.metadata["classified_ai"] == 1
    assert stats.metadata["classified_discard"] == 1
    assert [task["source"] for task in repository.tasks] == ["non_mainstream_media", "ai_source"]
    assert [job["source"] for job in pipeline.jobs] == ["non_mainstream_media", "ai_source"]
    assert len(classifier.calls) == 3
    assert (site.site_key, discard.source_item_id) in repository.seen


def test_prnewswire_classification_failure_leaves_release_unseen(monkeypatch) -> None:
    site = get_site_registry()["prnewswire_apac"]
    repository = InMemoryNonMainstreamMediaRepository()
    repository.sync_sources([site])
    pipeline = RecordingPipelineClient()

    class FailingClassifier:
        model = "test-mixed-classifier"

        def classify_fulltext(self, **_kwargs: object) -> MixedClassificationResult:
            raise RuntimeError("temporary classifier failure")

    worker = NonMainstreamMediaWorker(
        repository=repository,
        site_registry={site.site_key: site},
        pipeline_client=pipeline,
        mixed_classifier=FailingClassifier(),
    )
    existing = DiscoveredPage(
        source_item_id="https://www.prnewswire.com/apac/news-releases/old-302900000.html/",
        detail_url="https://www.prnewswire.com/apac/news-releases/old-302900000.html/",
        title="Existing release",
    )
    pages = [existing]
    monkeypatch.setattr(
        "packages.non_mainstream_media.worker.fetch_discovered_pages",
        lambda *args, **kwargs: list(pages),
    )
    worker.process_source(repository.list_sources()[0])

    new_page = DiscoveredPage(
        source_item_id="https://www.prnewswire.com/apac/news-releases/new-302900001.html/",
        detail_url="https://www.prnewswire.com/apac/news-releases/new-302900001.html/",
        title="New release",
    )
    pages.append(new_page)
    monkeypatch.setattr(
        "packages.non_mainstream_media.worker.fetch_article",
        lambda _site, page, **_kwargs: ParsedArticle(
            source_item_id=page.source_item_id,
            canonical_url=page.source_item_id,
            title=page.title or "",
            content="Full article text",
            published_at=None,
        ),
    )

    stats = worker.process_source(repository.list_sources()[0])

    assert stats.status == "parse_failed"
    assert (site.site_key, new_page.source_item_id) not in repository.seen
    assert not repository.tasks
    assert not pipeline.jobs


def test_prnewswire_fetch_html_can_force_utf8(monkeypatch) -> None:
    class FakeResponse:
        encoding = "ISO-8859-1"

        def raise_for_status(self) -> None:
            return None

        @property
        def text(self) -> str:
            return "ข่าวประชาสัมพันธ์" if self.encoding == "utf-8" else "garbled"

    monkeypatch.setattr(fetcher.requests, "get", lambda *_args, **_kwargs: FakeResponse())

    assert fetcher.fetch_html("https://www.prnewswire.com/apac/news-releases/news-releases-list/", timeout_seconds=1, encoding="utf-8") == "ข่าวประชาสัมพันธ์"
