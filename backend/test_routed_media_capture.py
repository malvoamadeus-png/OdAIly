from __future__ import annotations

import threading
from dataclasses import replace
from datetime import UTC, datetime
from html import escape
import json

import pytest

from packages.non_mainstream_media import fetcher
from packages.non_mainstream_media.models import DiscoveredPage, ParsedArticle, SourceRunStats
from packages.non_mainstream_media.repository import InMemoryNonMainstreamMediaRepository
from packages.non_mainstream_media.telegram_discovery import TelegramDiscoveryWorker
from packages.non_mainstream_media.worker import NonMainstreamMediaWorker
from packages.common.config import TelegramDiscoverySettings


COINDESK_URL = "https://www.coindesk.com/markets/2026/12/20/sample-story/"
DECRYPT_URL = "https://decrypt.co/123456/sample-story/"
PR_URL = "https://www.prnewswire.com/apac/news-releases/sample-story-302123456.html/"
NOW = datetime(2026, 12, 20, 6, 0, tzinfo=UTC)
BW_URL = "https://markets.financialcontent.com/stocks/article/bizwire-2026-12-20-sample-story/"
GN_URL = "https://www.globenewswire.com/news-release/2026/12/20/3424804/0/en/sample-story.html/"


def article_html(url: str, body: str, *, attributes: str = "") -> str:
    return f'''<html {attributes}><head><link rel="canonical" href="{url}">
    <meta property="article:published_time" content="2026-12-20T06:00:00Z">
    <meta property="og:title" content="Sample article"></head><body>{body}</body></html>'''


def test_coindesk_sitemap_reads_article_link_and_uses_real_body(monkeypatch):
    xml = f'''<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
    xmlns:news="http://www.google.com/schemas/sitemap-news/0.9"
    xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">
    <url><loc>{COINDESK_URL.rstrip('/')}</loc><news:news><news:title>Sample article</news:title>
    <news:publication_date>2026-12-20T06:00:00Z</news:publication_date></news:news>
    <image:image><image:loc>https://image.example/photo.png</image:loc></image:image></url></urlset>'''
    calls = []

    def read(url, *, timeout_seconds, route="direct"):
        calls.append((url, route))
        if "sitemap" in url:
            return xml
        if route in {"jina", "jina_scoped"}:
            return '<html><head><title>Vercel Security Checkpoint</title></head><main><p>Verify your browser</p></main></html>'
        if route == "direct":
            raise RuntimeError("403")
        return article_html(COINDESK_URL, """<div class="document-body"><p>Summary</p></div>
            <div class="article-content-wrapper"><div class="document-body"><p>First paragraph.</p></div>
            <div class="document-body"><p>Second paragraph.</p></div></div>
            <div class="document-body"><p>Unrelated article.</p></div>""")

    monkeypatch.setattr(fetcher, "fetch_routed_payload", read)
    site = fetcher.get_site_registry()["coindesk"]
    pages = fetcher.fetch_discovered_pages(site, timeout_seconds=1)
    assert [page.detail_url for page in pages] == [COINDESK_URL]
    assert pages[0].published_at == NOW
    article = fetcher.fetch_article(site, pages[0], timeout_seconds=1)
    assert article.content.splitlines() == ["First paragraph.", "Second paragraph."]
    assert article.metadata["capture_route"] == "jina_fresh"
    assert [route for _, route in calls] == ["jina_fresh", "jina", "jina_scoped", "direct", "jina_fresh"]


def test_coindesk_scoped_reader_preserves_body_without_link_destinations(monkeypatch):
    body = "The article reports [verified details](https://example.com/report). " * 8
    payload = json.dumps({"data": {"httpStatus": 200, "title": "Sample article", "finalUrl": COINDESK_URL, "content": body,
        "metadata": {"parsely-link": COINDESK_URL, "parsely-pub-date": NOW.isoformat()}}})

    def read(url, *, timeout_seconds, route="direct"):
        if route == "jina":
            return "<html><p>Security Checkpoint</p></html>"
        return payload

    monkeypatch.setattr(fetcher, "fetch_routed_payload", read)
    article = fetcher.fetch_article(fetcher.get_site_registry()["coindesk"], DiscoveredPage(COINDESK_URL, COINDESK_URL), timeout_seconds=1)
    assert article.metadata["capture_route"] == "jina_scoped"
    assert "verified details" in article.content
    assert "https://example.com/report" not in article.content


def test_decrypt_amp_fallback_and_original_canonical(monkeypatch):
    def read(url, **kwargs):
        if not url.endswith("?amp=1"):
            raise RuntimeError("503")
        return article_html(DECRYPT_URL, '<div style="word-break:break-word"><p>Actual article.</p></div>', attributes="amp")

    monkeypatch.setattr(fetcher, "fetch_routed_payload", read)
    page = DiscoveredPage(DECRYPT_URL, DECRYPT_URL, published_at=NOW)
    article = fetcher.fetch_article(fetcher.get_site_registry()["decrypt"], page, timeout_seconds=1)
    assert article.canonical_url == DECRYPT_URL
    assert article.content == "Actual article."
    assert article.metadata["capture_route"] == "amp"


def test_decrypt_structured_content_avoids_promotional_dom():
    html = article_html(DECRYPT_URL, '''<div class="post-content"><p>Ad placement.</p></div>
        <script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"post":{"content":"<p>Original article.</p>"}}}}</script>''')
    article = fetcher.parse_decrypt_article(html, page_url=DECRYPT_URL, source_item_id=DECRYPT_URL)
    assert article.content == "Original article."


def test_prnewswire_full_rss_requires_regional_identity_and_unique_title():
    body = "This release provides verified details. " * 20
    rss = f'''<rss><channel><item><title>Sample article</title>
        <link>https://en.prnasia.com/story/123456-0.shtml</link><pubDate>Sun, 20 Dec 2026 14:00:00 +0800</pubDate>
        <description>{escape('<p>' + body + '</p>')}</description></item></channel></rss>'''
    regional = '<a href="https://en.prnasia.com/releases/apac/sample-123456.shtml">Sample article</a>'
    page = DiscoveredPage(PR_URL, PR_URL, title="Sample article", published_at=NOW)
    matched = fetcher.enrich_prnewswire_asia_content([page], rss, regional)[0]
    assert matched.supplied_content
    article = fetcher.fetch_article(fetcher.get_site_registry()["prnewswire_apac"], matched, timeout_seconds=1)
    assert article.canonical_url == PR_URL
    assert article.metadata["capture_route"] == "asia_fulltext_rss"
    assert not fetcher.enrich_prnewswire_asia_content([page], rss, regional.replace("/apac/", "/global/"))[0].supplied_content
    assert not fetcher.enrich_prnewswire_asia_content([page, page], rss, regional)[0].supplied_content


def test_routed_article_rejects_different_canonical_even_with_body(monkeypatch):
    monkeypatch.setattr(fetcher, "fetch_routed_payload", lambda *args, **kwargs: article_html(PR_URL.replace("sample-story", "another-story"), '<div class="release-body"><p>Different article.</p></div>'))
    with pytest.raises(RuntimeError, match="canonical mismatch"):
        fetcher.fetch_article(fetcher.get_site_registry()["prnewswire_apac"], DiscoveredPage(PR_URL, PR_URL), timeout_seconds=1)


def wire_article_html(url):
    return f'''<html><head><link rel="canonical" href="{url}">
    <script type="application/ld+json">{{"@type":"NewsArticle","headline":"Sample release","datePublished":"2026-12-20T06:00:00Z"}}</script>
    </head><body><div itemprop="articleBody"><p>Actual release.</p><table><tr><td>Revenue</td><td>42 million</td></tr></table></div>
    <p>Unrelated page text.</p></body></html>'''


def test_business_wire_uses_paginated_wire_only_list_and_full_body(monkeypatch):
    calls = []
    html = f'''<div class="headline"><div class="title"><a href="{BW_URL}">Sample release</a></div></div>
    <div class="headline"><div class="title"><a href="{BW_URL.replace('bizwire-', 'gnwcq-')}">Other wire</a></div></div>'''

    def read(url, **kwargs):
        calls.append(url)
        return wire_article_html(BW_URL) if "/article/" in url else html

    monkeypatch.setattr(fetcher, "fetch_routed_payload", read)
    site = fetcher.get_site_registry()["business_wire"]
    assert site.source_group == "mixed_source" and site.pipeline_mode == "write_flow" and site.interval_seconds == 30
    pages = fetcher.fetch_discovered_pages(site, timeout_seconds=1)
    assert [page.detail_url for page in pages] == [BW_URL]
    assert len(calls) == 3 and "CurrentPage=2" in calls[-1]
    article = fetcher.fetch_article(site, pages[0], timeout_seconds=1)
    assert article.content == "Actual release. Revenue 42 million"
    assert article.published_at == NOW
    assert article.canonical_url == BW_URL


def test_globenewswire_uses_official_rss_host_and_keeps_original_identity(monkeypatch):
    calls = []
    rss = f'''<rss><channel><item><title>Sample release</title><link>{GN_URL.rstrip('/')}</link>
    <pubDate>Sun, 20 Dec 2026 06:00:00 GMT</pubDate><description>Only a summary.</description></item></channel></rss>'''
    actual_url = GN_URL.replace("www.globenewswire.com", "rss.globenewswire.com")

    def read(url, **kwargs):
        calls.append(url)
        return wire_article_html(actual_url) if "/news-release/" in url else rss

    monkeypatch.setattr(fetcher, "fetch_routed_payload", read)
    site = fetcher.get_site_registry()["globenewswire"]
    assert site.source_group == "mixed_source" and site.pipeline_mode == "write_flow" and site.interval_seconds == 30
    pages = fetcher.fetch_discovered_pages(site, timeout_seconds=1)
    assert len(calls) == 3 and [page.detail_url for page in pages] == [GN_URL]
    article = fetcher.fetch_article(site, pages[0], timeout_seconds=1)
    assert article.canonical_url == GN_URL and article.source_item_id == GN_URL
    assert article.content == "Actual release. Revenue 42 million"
    assert article.metadata["content_source_url"] == actual_url.rstrip("/")
    assert article.metadata["capture_route"] == "direct"
    monkeypatch.setattr(fetcher, "fetch_routed_payload", lambda *args, **kwargs: wire_article_html(actual_url.replace("3424804", "3424805")))
    with pytest.raises(RuntimeError, match="canonical mismatch"):
        fetcher.fetch_article(site, pages[0], timeout_seconds=1)


def test_routed_sources_run_while_other_source_is_blocked(monkeypatch):
    registry = fetcher.get_site_registry()
    registry = {key: registry[key] for key in ("coindesk", "decrypt", "a16z_crypto_posts")}
    repository = InMemoryNonMainstreamMediaRepository()
    worker = NonMainstreamMediaWorker(repository=repository, site_registry=registry)
    entered_serial = threading.Event()
    finished_routed = threading.Event()

    def process(source):
        if source.site_key == "a16z_crypto_posts":
            entered_serial.set()
            assert finished_routed.wait(3)
        elif source.site_key == "coindesk":
            assert entered_serial.wait(3)
            finished_routed.set()
            worker.stop()
        return SourceRunStats(source=source, status="success")

    monkeypatch.setattr(worker, "process_source", process)
    monkeypatch.setattr("packages.non_mainstream_media.worker.random.uniform", lambda *args: 0)
    worker.run_forever()
    assert finished_routed.is_set()


def test_all_media_sources_poll_independently_without_overlapping_same_site(monkeypatch):
    registry = fetcher.get_site_registry()
    keys = ("ft_crypto", "bloomberg_news", "businessinsider_latest", "thelec_china")
    registry = {key: replace(registry[key], interval_seconds=0.01) for key in keys}
    worker = NonMainstreamMediaWorker(repository=InMemoryNonMainstreamMediaRepository(), site_registry=registry)
    blocked = threading.Event()
    release = threading.Event()
    fast_twice = threading.Event()
    counts = dict.fromkeys(keys, 0)
    lock = threading.Lock()

    def process(source):
        with lock:
            counts[source.site_key] += 1
            count = counts[source.site_key]
        if source.site_key == "ft_crypto":
            blocked.set()
            assert release.wait(4)
        elif source.site_key == "bloomberg_news":
            assert blocked.wait(4)
            if count == 2:
                fast_twice.set()
                worker.stop()
                release.set()
        return SourceRunStats(source=source, status="success")

    monkeypatch.setattr(worker, "process_source", process)
    monkeypatch.setattr("packages.non_mainstream_media.worker.random.uniform", lambda *args: 0)
    worker.run_forever()
    assert fast_twice.is_set()
    assert counts["ft_crypto"] == 1
    assert counts["businessinsider_latest"] >= 1
    assert counts["thelec_china"] >= 1


def test_media_once_keeps_other_sites_running_after_source_exception(monkeypatch):
    registry = fetcher.get_site_registry()
    keys = ("ft_crypto", "bloomberg_news")
    worker = NonMainstreamMediaWorker(
        repository=InMemoryNonMainstreamMediaRepository(),
        site_registry={key: registry[key] for key in keys},
    )
    started = threading.Barrier(2)

    def process(source):
        started.wait(timeout=3)
        if source.site_key == "ft_crypto":
            raise RuntimeError("source failure")
        return SourceRunStats(source=source, status="success")

    monkeypatch.setattr(worker, "process_source", process)
    results = {item.source.site_key: item for item in worker.run_once()}
    assert results["ft_crypto"].status == "fetch_failed"
    assert results["bloomberg_news"].status == "success"


def test_discovered_article_is_retried_even_when_next_discovery_fails(monkeypatch):
    site = fetcher.get_site_registry()["decrypt"]
    repository = InMemoryNonMainstreamMediaRepository()
    repository.sync_sources([site])
    source = repository.list_sources()[0]
    repository.mark_source_seeded(source, [])
    source = repository.list_sources()[0]
    now = datetime.now(UTC)
    page = DiscoveredPage(DECRYPT_URL, DECRYPT_URL, published_at=now)
    worker = NonMainstreamMediaWorker(repository=repository, site_registry={site.site_key: site})

    def fail(*args, **kwargs):
        raise RuntimeError("temporary network failure")

    monkeypatch.setattr("packages.non_mainstream_media.worker.fetch_discovered_pages", lambda *args, **kwargs: [page])
    monkeypatch.setattr("packages.non_mainstream_media.worker.fetch_article", fail)
    assert worker.process_source(source).status == "parse_failed"
    assert (site.site_key, page.source_item_id) not in repository.seen

    monkeypatch.setattr("packages.non_mainstream_media.worker.fetch_discovered_pages", fail)
    monkeypatch.setattr("packages.non_mainstream_media.worker.fetch_article", lambda *args, **kwargs: ParsedArticle(page.source_item_id, page.detail_url, "Sample", "Body", now))
    result = worker.process_source(source)
    assert result.saved_count == 1
    assert (site.site_key, page.source_item_id) in repository.seen


def test_telegram_retry_queues_are_isolated_by_site(monkeypatch):
    registry = {key: fetcher.get_site_registry()[key] for key in ("coindesk", "decrypt")}
    repository = InMemoryNonMainstreamMediaRepository()
    repository.sync_sources(list(registry.values()))
    clock = [0.0]
    worker = TelegramDiscoveryWorker(
        repository=repository,
        settings=TelegramDiscoverySettings(api_id=1, api_hash="fixture", session_path="fixture"),
        site_registry=registry,
        clock=lambda: clock[0],
    )
    sites = {source.site_key: source for source in repository.list_sources()}
    worker._schedule_retry(source=sites["coindesk"], site_key="coindesk", url=COINDESK_URL, message_id=1, retry_attempt=1)
    worker._schedule_retry(source=sites["decrypt"], site_key="decrypt", url=DECRYPT_URL, message_id=2, retry_attempt=1)
    clock[0] = 121.0
    calls = []

    def retry(*, site_key, **kwargs):
        calls.append(site_key)
        return False, "503"

    monkeypatch.setattr(worker, "_attempt_fetch", retry)
    assert worker.process_retry_tasks("decrypt")[0]["site_key"] == "decrypt"
    assert calls == ["decrypt"]
    assert worker.process_retry_tasks("coindesk")[0]["site_key"] == "coindesk"
    assert calls == ["decrypt", "coindesk"]
