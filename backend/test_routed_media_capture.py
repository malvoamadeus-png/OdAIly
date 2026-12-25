from __future__ import annotations

import threading
from dataclasses import replace
from datetime import UTC, datetime
from html import escape
import json

import pytest

from packages.non_mainstream_media import fetcher
from packages.non_mainstream_media.models import DiscoveredPage, MixedClassificationResult, ParsedArticle, SourceRunStats
from packages.non_mainstream_media.repository import InMemoryNonMainstreamMediaRepository
from packages.non_mainstream_media.telegram_discovery import TelegramDiscoveryWorker
from packages.non_mainstream_media.tradingview_wire_sse import (
    parse_tradingview_wire_story,
    render_tradingview_ast_description,
    resolve_official_wire_url,
)
from packages.non_mainstream_media.worker import (
    NonMainstreamMediaWorker,
    next_wire_poll_delay_seconds,
    wire_title_fingerprint,
)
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


def test_business_wire_uses_single_page_wire_only_list_and_full_body(monkeypatch):
    calls = []
    html = f'''<div class="headline"><div class="title"><a href="{BW_URL}">Sample release</a></div></div>
    <div class="headline"><div class="title"><a href="{BW_URL.replace('bizwire-', 'gnwcq-')}">Other wire</a></div></div>'''

    def read(url, **kwargs):
        calls.append(url)
        return wire_article_html(BW_URL) if "/article/" in url else html

    monkeypatch.setattr(fetcher, "fetch_routed_payload", read)
    site = fetcher.get_site_registry()["business_wire"]
    assert site.source_group == "mixed_source" and site.pipeline_mode == "write_flow" and site.interval_seconds == 10
    pages = fetcher.fetch_discovered_pages(site, timeout_seconds=1)
    assert [page.detail_url for page in pages] == [BW_URL]
    assert len(calls) == 1 and "CurrentPage=" not in calls[0]
    article = fetcher.fetch_article(site, pages[0], timeout_seconds=1)
    assert article.content == "Actual release. Revenue 42 million"
    assert article.published_at == NOW
    assert article.canonical_url == BW_URL


def test_globenewswire_uses_official_rss_host_and_keeps_original_identity(monkeypatch):
    calls = []
    gnw_fc_url = "https://markets.financialcontent.com/stocks/article/gnwcq-2026-12-20-sample-fc-release/"
    fc_html = f'''<div class="headline"><div class="title"><a href="{gnw_fc_url}">Sample FC release</a></div></div>
    <div class="headline"><div class="title"><a href="{BW_URL}">Other wire</a></div></div>'''
    rss = f'''<rss><channel><item><title>Sample release</title><link>{GN_URL.rstrip('/')}</link>
    <pubDate>Sun, 20 Dec 2026 06:00:00 GMT</pubDate><description>Only a summary.</description></item></channel></rss>'''
    actual_url = GN_URL.replace("www.globenewswire.com", "rss.globenewswire.com")

    def read(url, **kwargs):
        calls.append(url)
        if url == fetcher.GLOBENEWSWIRE_FC_LIST_URL:
            return fc_html
        if "/stocks/article/gnwcq-" in url:
            return wire_article_html(gnw_fc_url)
        return wire_article_html(actual_url) if "/news-release/" in url else rss

    monkeypatch.setattr(fetcher, "fetch_routed_payload", read)
    site = fetcher.get_site_registry()["globenewswire"]
    assert site.source_group == "mixed_source" and site.pipeline_mode == "write_flow" and site.interval_seconds == 10
    pages = fetcher.fetch_discovered_pages(site, timeout_seconds=1)
    rss_calls = [url for url in calls if "rss.globenewswire.com" in url]
    assert fetcher.GLOBENEWSWIRE_FC_LIST_URL in calls
    assert len(rss_calls) == 5 and all("?_=" in url for url in rss_calls)
    pages_by_url = {page.detail_url: page for page in pages}
    assert set(pages_by_url) == {gnw_fc_url, GN_URL}

    fc_article = fetcher.fetch_article(site, pages_by_url[gnw_fc_url], timeout_seconds=1)
    assert fc_article.canonical_url == gnw_fc_url and fc_article.source_item_id == gnw_fc_url
    assert fc_article.content == "Actual release. Revenue 42 million"
    assert fc_article.metadata["capture_route"] == "financialcontent_gnwcq"

    article = fetcher.fetch_article(site, pages_by_url[GN_URL], timeout_seconds=1)
    assert article.canonical_url == GN_URL and article.source_item_id == GN_URL
    assert article.content == "Actual release. Revenue 42 million"
    assert article.metadata["content_source_url"] == actual_url.rstrip("/")
    assert article.metadata["capture_route"] == "direct"

    # Percent-encoding case difference (%C3%A7 vs %c3%a7) must match cleanly.
    upper_url = "https://www.globenewswire.com/news-release/2026/12/20/3424804/0/fr/renfor%C3%A7ant.html/"
    lower_rss_canonical = "https://rss.globenewswire.com/news-release/2026/12/20/3424804/0/fr/renfor%c3%a7ant.html/"
    monkeypatch.setattr(fetcher, "fetch_routed_payload", lambda *args, **kwargs: wire_article_html(lower_rss_canonical))
    french_article = fetcher.fetch_article(site, DiscoveredPage(upper_url, upper_url), timeout_seconds=1)
    assert french_article.canonical_url == upper_url

    monkeypatch.setattr(fetcher, "fetch_routed_payload", lambda *args, **kwargs: wire_article_html(actual_url.replace("3424804", "3424805")))
    with pytest.raises(RuntimeError, match="canonical mismatch"):
        fetcher.fetch_article(site, pages_by_url[GN_URL], timeout_seconds=1)


def test_globenewswire_discovery_isolates_fc_failure_from_rss(monkeypatch):
    rss = f'''<rss><channel><item><title>Sample release</title><link>{GN_URL.rstrip('/')}</link>
    <pubDate>Sun, 20 Dec 2026 06:00:00 GMT</pubDate><description>Summary.</description></item></channel></rss>'''

    def read(url, **kwargs):
        if url == fetcher.GLOBENEWSWIRE_FC_LIST_URL:
            raise RuntimeError("financialcontent temporary error")
        return rss

    monkeypatch.setattr(fetcher, "fetch_routed_payload", read)
    site = fetcher.get_site_registry()["globenewswire"]
    pages = fetcher.fetch_discovered_pages(site, timeout_seconds=1)
    assert [page.detail_url for page in pages] == [GN_URL]


def test_tv_sse_retries_404_once_and_does_not_retry_410(monkeypatch):
    import threading
    import requests
    from packages.non_mainstream_media import tradingview_wire_sse as tv_sse

    class _FakeResp:
        def __init__(self, status_code, payload=None):
            self.status_code = status_code
            self._payload = payload or {}

        def raise_for_status(self):
            if self.status_code >= 400:
                err = requests.HTTPError(f"{self.status_code} error")
                err.response = self
                raise err

        def json(self):
            return self._payload

    calls = []
    emitted = []
    monkeypatch.setattr(tv_sse, "_STORY_404_RETRY_DELAY_SECONDS", 0.01)

    def fake_get(url, **kwargs):
        calls.append(url)
        if "gnw-retry" in url and len(calls) == 1:
            return _FakeResp(404)
        if "gnw-retry" in url:
            return _FakeResp(
                200,
                {
                    "id": "globenewswire:gnw-retry:0",
                    "provider": {"id": "globenewswire"},
                    "title": "Sample GNW Release",
                    "published": int(NOW.timestamp()),
                    "link": GN_URL.rstrip("/"),
                    "shortDescription": "A" * 140,
                },
            )
        return _FakeResp(410)

    monkeypatch.setattr(tv_sse.requests, "get", fake_get)
    listener = tv_sse.TradingViewWireSSEListener(
        on_article=lambda site_key, article: emitted.append((site_key, article)),
        stop_event=threading.Event(),
    )
    listener._fetch_and_emit("globenewswire:gnw-retry:0")
    assert len(calls) == 2
    assert len(emitted) == 1 and emitted[0][0] == "globenewswire"

    calls.clear()
    listener._fetch_and_emit("prnewswire:cancelled:0")
    assert len(calls) == 1


def test_prnewswire_global_discovery_and_article_fetch(monkeypatch):
    global_url = "https://www.prnewswire.com/news-releases/sample-global-release-302999999.html/"
    rss = f'''<rss><channel><item><title>Global release</title><link>{global_url.rstrip('/')}</link>
    <pubDate>Sun, 20 Dec 2026 06:00:00 +0000</pubDate><description>Summary text.</description></item></channel></rss>'''
    sitemap_url = "https://www.prnewswire.com/news-releases/sitemap-only-302999998.html/"
    sitemap = f'''<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
    xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">
    <url><loc>{sitemap_url.rstrip('/')}</loc><news:news><news:title>Sitemap release</news:title>
    <news:publication_date>2026-12-20T06:00:00Z</news:publication_date></news:news></url></urlset>'''
    calls = []

    def read(url, *, timeout_seconds, route="direct"):
        calls.append((url, route))
        if "sitemap-news.xml" in url:
            return sitemap
        if url.endswith(".rss"):
            return rss
        return article_html(global_url, '<div class="release-body"><p>Global press release body.</p></div>')

    monkeypatch.setattr(fetcher, "fetch_routed_payload", read)
    site = fetcher.get_site_registry()["prnewswire_global"]
    assert site.source_group == "mixed_source" and site.pipeline_mode == "write_flow" and site.interval_seconds == 15
    pages = fetcher.fetch_discovered_pages(site, timeout_seconds=1)
    assert {page.detail_url for page in pages} == {global_url, sitemap_url}
    article = fetcher.fetch_article(site, DiscoveredPage(global_url, global_url), timeout_seconds=1)
    assert article.canonical_url == global_url
    assert article.content == "Global press release body."


def test_prnewswire_language_filtering_drops_translated_duplicates(monkeypatch):
    en_rss_url = "https://www.prnewswire.com/news-releases/en-release-302900001.html/"
    de_rss_url = "https://www.prnewswire.com/news-releases/de-release-302900002.html/"
    en_sm_url = "https://www.prnewswire.com/news-releases/en-sm-302900003.html/"
    fr_sm_url = "https://www.prnewswire.com/news-releases/fr-sm-302900004.html/"
    rss = f'''<rss xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
    <item><title>English release</title><link>{en_rss_url.rstrip('/')}</link>
    <pubDate>Wed, 23 Dec 2026 01:00:00 +0000</pubDate><dc:language>en-us</dc:language></item>
    <item><title>German translation</title><link>{de_rss_url.rstrip('/')}</link>
    <pubDate>Wed, 23 Dec 2026 01:00:00 +0000</pubDate><dc:language>de</dc:language></item>
    </channel></rss>'''
    sitemap = f'''<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
    xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">
    <url><loc>{en_sm_url.rstrip('/')}</loc><news:news><news:publication><news:language>en</news:language></news:publication>
    <news:title>EN sitemap</news:title><news:publication_date>2026-12-23T01:00:00Z</news:publication_date></news:news></url>
    <url><loc>{fr_sm_url.rstrip('/')}</loc><news:news><news:publication><news:language>fr</news:language></news:publication>
    <news:title>FR sitemap</news:title><news:publication_date>2026-12-23T01:00:00Z</news:publication_date></news:news></url>
    </urlset>'''
    assert [p.detail_url for p in fetcher.discover_prnewswire_global_rss_pages(rss)] == [en_rss_url]
    monkeypatch.setattr(
        fetcher,
        "fetch_routed_payload",
        lambda url, **kwargs: sitemap if "sitemap-news.xml" in url else rss,
    )
    pages = fetcher.fetch_discovered_pages(fetcher.get_site_registry()["prnewswire_global"], timeout_seconds=1)
    assert {p.detail_url for p in pages} == {en_rss_url, en_sm_url}

    apac_en = "https://www.prnewswire.com/apac/news-releases/apac-en-302900010.html/"
    apac_zh = "https://www.prnewswire.com/apac/news-releases/apac-zh-302900011.html/"
    apac_ms = "https://www.prnewswire.com/apac/news-releases/apac-ms-302900012.html/"
    apac_rss = f'''<rss xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
    <item><title>APAC EN</title><link>{apac_en.rstrip('/')}</link><dc:language>en-us</dc:language></item>
    <item><title>APAC ZH</title><link>{apac_zh.rstrip('/')}</link><dc:language>zh-cn</dc:language></item>
    <item><title>APAC MS</title><link>{apac_ms.rstrip('/')}</link><dc:language>ms</dc:language></item>
    </channel></rss>'''
    assert {p.detail_url for p in fetcher.discover_prnewswire_rss_pages(apac_rss)} == {apac_en, apac_zh}


def test_businessinsider_merges_uncached_sitemap_with_latest_fallback(monkeypatch):
    sm_url = "https://www.businessinsider.com/chip-stocks-fall-export-curbs-bill-ai-nvda-amd-asml-2026-12/"
    latest_only_url = "https://www.businessinsider.com/latest-only-story-2026-12/"
    sitemap = f'''<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
    xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">
    <url><loc>{sm_url.rstrip('/')}</loc><news:news><news:publication><news:language>en</news:language></news:publication>
    <news:title>Chip stocks tumble</news:title>
    <news:publication_date>2026-12-22T22:20:14.636Z</news:publication_date></news:news></url>
    </urlset>'''
    latest_html = f'''<a href="{sm_url}">Fallback anchor text</a><a href="{latest_only_url}">Latest only</a>'''
    calls: list[str] = []

    def fake_fetch(url, **kwargs):
        calls.append(url)
        if url == fetcher.BUSINESS_INSIDER_NEWS_SITEMAP_URL:
            return sitemap
        return latest_html

    monkeypatch.setattr(fetcher, "_bi_latest_last_fetched_at", None)
    monkeypatch.setattr(fetcher, "fetch_html", fake_fetch)
    site = fetcher.get_site_registry()["businessinsider_latest"]
    assert site.interval_seconds == 10
    pages = fetcher.fetch_discovered_pages(site, timeout_seconds=1)
    by_url = {p.detail_url: p for p in pages}
    assert set(by_url) == {sm_url, latest_only_url}
    assert set(calls) == {fetcher.BUSINESS_INSIDER_NEWS_SITEMAP_URL, site.list_url}
    # Sitemap entry must win so title and exact publication timestamp are preserved.
    assert by_url[sm_url].title == "Chip stocks tumble"
    assert by_url[sm_url].published_at is not None
    assert by_url[sm_url].published_at_raw == "2026-12-22T22:20:14.636Z"

    # Within the fallback interval, a healthy sitemap poll must skip cached /latest.
    calls.clear()
    sitemap_only_pages = fetcher.fetch_discovered_pages(site, timeout_seconds=1)
    assert {p.detail_url for p in sitemap_only_pages} == {sm_url}
    assert calls == [fetcher.BUSINESS_INSIDER_NEWS_SITEMAP_URL]

    # Single-source error isolation: if sitemap fails, /latest still runs immediately.
    calls.clear()

    def sitemap_fails(url, **kwargs):
        calls.append(url)
        if url == fetcher.BUSINESS_INSIDER_NEWS_SITEMAP_URL:
            raise RuntimeError("sitemap timeout")
        return latest_html

    monkeypatch.setattr(fetcher, "fetch_html", sitemap_fails)
    fallback_pages = fetcher.fetch_discovered_pages(site, timeout_seconds=1)
    assert {p.detail_url for p in fallback_pages} == {sm_url, latest_only_url}
    assert calls == [fetcher.BUSINESS_INSIDER_NEWS_SITEMAP_URL, site.list_url]


def test_tradingview_wire_ast_and_story_parsing():
    ast_doc = {
        "type": "root",
        "children": [
            {
                "type": "p",
                "children": [
                    "Acme Corp (",
                    {"type": "symbol", "params": {"symbol": "NASDAQ:ACME", "text": "NASDAQ:ACME"}},
                    ") announced ",
                    {"type": "b", "children": ["an AI launch"]},
                    ".",
                ],
            },
            {"type": "p", "children": ["Read more at ", {"type": "a", "params": {"linkText": "acme.com"}, "children": []}]},
        ],
    }
    text = render_tradingview_ast_description(ast_doc)
    assert "Acme Corp (NASDAQ:ACME) announced an AI launch." in text
    assert "Read more at acme.com" in text

    now_ts = int(NOW.timestamp())
    bw_res = parse_tradingview_wire_story({
        "id": "business_wire:abc:0",
        "provider": {"id": "business_wire"},
        "title": "Acme AI Launch",
        "published": now_ts,
        "storyPath": "/news/business_wire:abc:0-acme-ai-launch/",
        "astDescription": ast_doc,
        "relatedSymbols": [{"symbol": "NASDAQ:ACME"}],
    })
    assert bw_res is not None
    bw_site, bw_article = bw_res
    assert bw_site == "business_wire"
    assert bw_article.canonical_url == "https://www.tradingview.com/news/business_wire:abc:0-acme-ai-launch/"
    assert bw_article.metadata["capture_route"] == "tradingview_sse"
    assert bw_article.metadata["related_symbols"] == ["NASDAQ:ACME"]

    gnw_res = parse_tradingview_wire_story({
        "id": "globenewswire:xyz:0",
        "provider": {"id": "globenewswire"},
        "title": "GNW Official Link Story",
        "published": now_ts,
        "link": GN_URL.rstrip("/"),
        "storyPath": "/news/globenewswire:xyz:0-gnw/",
        "astDescription": ast_doc,
    })
    assert gnw_res is not None
    assert gnw_res[0] == "globenewswire"
    assert gnw_res[1].canonical_url == GN_URL

    prn_res = parse_tradingview_wire_story({
        "id": "prnewswire:123:0",
        "provider": "prnewswire",
        "title": "PRN Story",
        "published": now_ts,
        "storyPath": "/news/prnewswire:123:0-prn/",
        "astDescription": ast_doc,
    }, prn_target_site_key="prnewswire_global")
    assert prn_res is not None
    assert prn_res[0] == "prnewswire_global"

    assert parse_tradingview_wire_story({
        "id": "reuters:1:0",
        "provider": {"id": "reuters"},
        "title": "Ignored",
        "published": now_ts,
        "astDescription": ast_doc,
    }) is None


def test_cross_channel_wire_dedup_between_tv_sse_and_polls(monkeypatch):
    registry = {key: fetcher.get_site_registry()[key] for key in ("business_wire", "prnewswire_apac", "prnewswire_global")}
    repository = InMemoryNonMainstreamMediaRepository()
    repository.sync_sources(list(registry.values()))
    for src in repository.list_sources():
        repository.mark_source_seeded(src, [])

    class CountingClassifier:
        model = "test-classifier"

        def __init__(self):
            self.calls = 0

        def classify_fulltext(self, **kwargs):
            self.calls += 1
            return MixedClassificationResult(target="ai", reason="test")

    classifier = CountingClassifier()
    worker = NonMainstreamMediaWorker(
        repository=repository,
        site_registry=registry,
        mixed_classifier=classifier,
        enable_tv_sse=False,
    )
    worker.load_snapshot()
    now = datetime.now(UTC)

    # 1. TV SSE ingests a PR Newswire Global story first
    prn_article = ParsedArticle(
        source_item_id="https://www.tradingview.com/news/prnewswire:999:0-hashkey-ai-report/",
        canonical_url="https://www.tradingview.com/news/prnewswire:999:0-hashkey-ai-report/",
        title="HashKey Unveils New AI Digital Asset Outlook 2027",
        content="Full text of the AI digital asset outlook.",
        published_at=now,
        metadata={"capture_route": "tradingview_sse", "tv_story_id": "prnewswire:999:0"},
    )
    assert worker.ingest_fast_wire_article("prnewswire_global", prn_article) == "saved"
    assert len(repository.tasks) == 1
    assert classifier.calls == 1

    # 2. Duplicate TV SSE event for the same story is skipped
    assert worker.ingest_fast_wire_article("prnewswire_global", prn_article) == "duplicate"
    assert len(repository.tasks) == 1
    assert classifier.calls == 1

    # 3. Later PR Newswire APAC poll sees the same title+date under a different URL -> skipped without fetch/LLM!
    apac_source = next(s for s in repository.list_sources() if s.site_key == "prnewswire_apac")
    apac_page = DiscoveredPage(
        source_item_id="https://www.prnewswire.com/apac/news-releases/hashkey-ai-report-302999111.html/",
        detail_url="https://www.prnewswire.com/apac/news-releases/hashkey-ai-report-302999111.html/",
        title="HashKey Unveils New AI Digital Asset Outlook 2027!",
        published_at=now,
    )
    monkeypatch.setattr("packages.non_mainstream_media.worker.fetch_discovered_pages", lambda *a, **kw: [apac_page])
    monkeypatch.setattr("packages.non_mainstream_media.worker.fetch_article", lambda *a, **kw: pytest.fail("should skip duplicate before fetch"))
    stats = worker.process_source(apac_source)
    assert stats.status == "success"
    assert stats.saved_count == 0
    assert len(repository.tasks) == 1
    assert classifier.calls == 1
    assert (apac_source.site_key, apac_page.source_item_id) in repository.seen


def test_wire_pages_process_concurrently_without_head_of_line_blocking(monkeypatch):
    site = fetcher.get_site_registry()["business_wire"]
    repository = InMemoryNonMainstreamMediaRepository()
    repository.sync_sources([site])
    source = repository.list_sources()[0]
    repository.mark_source_seeded(source, [])
    source = repository.list_sources()[0]
    now = datetime.now(UTC)
    pages = [
        DiscoveredPage(f"{BW_URL[:-1]}-{idx}/", f"{BW_URL[:-1]}-{idx}/", title=f"Unique Wire Release Number {idx}", published_at=now)
        for idx in range(3)
    ]
    barrier = threading.Barrier(3, timeout=3)

    class PassClassifier:
        model = "test-classifier"

        def classify_fulltext(self, **kwargs):
            return MixedClassificationResult(target="ai", reason="test")

    def fake_fetch(_site, page, **_kwargs):
        barrier.wait()
        return ParsedArticle(page.source_item_id, page.detail_url, page.title or "", "Body text", now)

    worker = NonMainstreamMediaWorker(
        repository=repository,
        site_registry={site.site_key: site},
        mixed_classifier=PassClassifier(),
        enable_tv_sse=False,
    )
    monkeypatch.setattr("packages.non_mainstream_media.worker.fetch_discovered_pages", lambda *a, **kw: pages)
    monkeypatch.setattr("packages.non_mainstream_media.worker.fetch_article", fake_fetch)
    stats = worker.process_source(source)
    assert stats.status == "success"
    assert stats.saved_count == 3
    assert stats.metadata["classified_ai"] == 3


def test_next_wire_poll_delay_aligns_to_minute_pulses():
    # At :01.0, next pulse with >= 3s lead for 10s interval is :08 -> 7.0s
    assert next_wire_poll_delay_seconds(10, now_epoch=61.0) == pytest.approx(7.0)
    # At :54.0, wraps to next minute :03 -> 9.0s
    assert next_wire_poll_delay_seconds(10, now_epoch=114.0) == pytest.approx(9.0)
    # At :00.0 for 15s interval, next pulse is :04 -> 4.0s
    assert next_wire_poll_delay_seconds(15, now_epoch=60.0) == pytest.approx(4.0)
    # Tiny test interval preserved
    assert next_wire_poll_delay_seconds(0.05, now_epoch=60.0) == pytest.approx(0.05)


def test_resolve_official_wire_url_for_prnewswire_and_business_wire():
    target_title = "Metalpha Eyes Encore Success with Launch of Flagship Fund II"
    uk_link = "https://www.prnewswire.co.uk/news-releases/metalpha-302972648.html"
    com_link = "https://www.prnewswire.com/news-releases/metalpha-302972648.html"

    def fake_prn_fetch(url: str) -> str:
        if "prnewswire.co.uk" in url:
            return f"<rss><channel><item><title>{target_title}</title><link>{uk_link}</link></item></channel></rss>"
        if "sitemap-news.xml" in url:
            return (
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
                'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">'
                f"<url><loc>{com_link}</loc><news:news><news:title>{target_title}</news:title></news:news></url></urlset>"
            )
        return "<rss><channel></channel></rss>"

    assert resolve_official_wire_url("prnewswire", target_title, fetch_text=fake_prn_fetch) == com_link

    # Fallback to StockAnalysis __data.json when official RSS/sitemap miss
    def fake_sa_only_fetch(url: str) -> str:
        if "press-releases/__data.json" in url:
            return json.dumps({
                "nodes": [
                    {},
                    {"data": [
                        {"data": 1},
                        [2],
                        {"title": 3, "source": 4, "url": 5},
                        target_title,
                        "PR Newswire",
                        "/news/pr/374672-metalpha/",
                    ]},
                ]
            })
        if "/news/pr/374672-metalpha/__data.json" in url:
            return json.dumps({
                "nodes": [
                    {},
                    {"data": [
                        {"release": 1},
                        {"source": 2},
                        {"url": 3},
                        com_link,
                    ]},
                ]
            })
        return "<rss><channel></channel></rss>"

    assert resolve_official_wire_url("prnewswire", target_title, fetch_text=fake_sa_only_fetch) == com_link

    # Business Wire resolution via FinancialContent article HTML
    bw_title = "Altria Announces Further Improved Possible Offer"
    fc_article = "https://markets.financialcontent.com/stocks/article/bizwire-2026-12-21-altria"
    bw_official = "https://www.businesswire.com/news/home/20261220907767/en/"

    def fake_bw_fetch(url: str) -> str:
        if url.endswith("/stocks/news/bizwire"):
            return f'<div class="headline"><div class="title"><a href="{fc_article}">{bw_title}</a></div></div>'
        if url == fc_article:
            return f'<html><body><a href="{bw_official}">View source on Business Wire</a></body></html>'
        raise RuntimeError(url)

    assert resolve_official_wire_url("business_wire", bw_title, fetch_text=fake_bw_fetch) == bw_official


def test_tv_sse_resolves_official_url_only_for_kept_articles(monkeypatch):
    monkeypatch.setenv("ODAILY_WIRE_OFFICIAL_URL_MODE", "sync")
    registry = {key: fetcher.get_site_registry()[key] for key in ("prnewswire_global", "prnewswire_apac")}
    repository = InMemoryNonMainstreamMediaRepository()
    repository.sync_sources(list(registry.values()))
    for src in repository.list_sources():
        repository.mark_source_seeded(src, [])

    class SelectiveClassifier:
        model = "test-classifier"

        def classify_fulltext(self, **kwargs):
            target = "discard" if "Skip" in str(kwargs["title"]) else "crypto"
            return MixedClassificationResult(target=target, reason="test")

    resolve_calls: list[tuple[str, str]] = []
    official_url = "https://www.prnewswire.com/news-releases/metalpha-302972648.html"

    def fake_resolve(provider_id: str, title: str, **_kwargs):
        resolve_calls.append((provider_id, title))
        return official_url

    monkeypatch.setattr("packages.non_mainstream_media.worker.resolve_official_wire_url", fake_resolve)
    worker = NonMainstreamMediaWorker(
        repository=repository,
        site_registry=registry,
        mixed_classifier=SelectiveClassifier(),
        enable_tv_sse=False,
    )
    worker.load_snapshot()
    now = datetime.now(UTC)

    discard_tv = "https://www.tradingview.com/news/prnewswire:111:0-skip-story/"
    discard_art = ParsedArticle(
        source_item_id=discard_tv,
        canonical_url=discard_tv,
        title="Skip Unrelated Release Story",
        content="General corporate news.",
        published_at=now,
        metadata={"capture_route": "tradingview_sse", "tv_provider": "prnewswire", "tv_story_id": "prnewswire:111:0"},
    )
    assert worker.ingest_fast_wire_article("prnewswire_global", discard_art) == "discard"
    assert resolve_calls == []

    kept_tv = "https://www.tradingview.com/news/prnewswire:222:0-metalpha-btc/"
    kept_art = ParsedArticle(
        source_item_id=kept_tv,
        canonical_url=kept_tv,
        title="Metalpha Launches Flagship Fund II for Bitcoin",
        content="Bitcoin fund announcement.",
        published_at=now,
        metadata={"capture_route": "tradingview_sse", "tv_provider": "prnewswire", "tv_story_id": "prnewswire:222:0"},
    )
    assert worker.ingest_fast_wire_article("prnewswire_global", kept_art) == "saved"
    assert resolve_calls == [("prnewswire", kept_art.title)]
    saved_task = repository.tasks[0]
    assert saved_task["source_url"] == official_url + "/"
    assert saved_task["metadata"]["tv_story_url"] == kept_tv
    assert saved_task["metadata"]["official_url_resolved"] is True
    assert ("prnewswire_global", official_url + "/") in repository.seen
    assert ("prnewswire_global", kept_tv) in repository.seen
    assert worker.ingest_fast_wire_article("prnewswire_global", kept_art) == "duplicate"


def test_tv_sse_defers_official_url_resolution_off_the_fast_lane(monkeypatch):
    monkeypatch.delenv("ODAILY_WIRE_OFFICIAL_URL_MODE", raising=False)
    registry = {key: fetcher.get_site_registry()[key] for key in ("prnewswire_global", "prnewswire_apac")}
    repository = InMemoryNonMainstreamMediaRepository()
    repository.sync_sources(list(registry.values()))
    for src in repository.list_sources():
        repository.mark_source_seeded(src, [])

    class CryptoClassifier:
        model = "test-classifier"

        def classify_fulltext(self, **kwargs):
            return MixedClassificationResult(target="crypto", reason="test")

    official_url = "https://www.prnewswire.com/news-releases/metalpha-302972648.html"
    attempts: list[str] = []

    def fake_resolve(provider_id: str, title: str, **_kwargs):
        attempts.append(provider_id)
        # First attempt misses (official feed still cached), second attempt hits.
        return official_url if len(attempts) >= 2 else None

    monkeypatch.setattr("packages.non_mainstream_media.worker.resolve_official_wire_url", fake_resolve)
    worker = NonMainstreamMediaWorker(
        repository=repository,
        site_registry=registry,
        mixed_classifier=CryptoClassifier(),
        enable_tv_sse=False,
    )
    worker.official_url_retry_delays = (0.0, 0.0)
    worker.load_snapshot()

    kept_tv = "https://www.tradingview.com/news/prnewswire:333:0-metalpha-btc/"
    kept_art = ParsedArticle(
        source_item_id=kept_tv,
        canonical_url=kept_tv,
        title="Metalpha Launches Flagship Fund II for Bitcoin",
        content="Bitcoin fund announcement.",
        published_at=datetime.now(UTC),
        metadata={"capture_route": "tradingview_sse", "tv_provider": "prnewswire", "tv_story_id": "prnewswire:333:0"},
    )
    assert worker.ingest_fast_wire_article("prnewswire_global", kept_art) == "saved"
    saved_task = repository.tasks[0]
    # Saved immediately with the TradingView URL as identity.
    assert saved_task["source_item_id"] == kept_tv

    executor = worker._official_url_executor
    assert executor is not None
    executor.shutdown(wait=True)

    assert attempts == ["prnewswire", "prnewswire"]
    assert saved_task["source_item_id"] == kept_tv
    assert saved_task["source_url"] == official_url + "/"
    assert saved_task["metadata"]["tv_story_url"] == kept_tv
    assert saved_task["metadata"]["official_url_resolved"] is True
    assert ("prnewswire_global", official_url + "/") in repository.seen
    assert worker.ingest_fast_wire_article("prnewswire_global", kept_art) == "duplicate"


def test_mixed_source_strict_two_branch_routing(monkeypatch):
    from packages.non_mainstream_media.models import MixedClassificationResult

    monkeypatch.setenv("ODAILY_EQUITY_JURY_MODE", "active")
    monkeypatch.setenv("ODAILY_LOCAL_CLASSIFIER_URL", "http://127.0.0.1:8788")
    monkeypatch.delenv("ODAILY_LOCAL_MIXED_SOURCE_MODE", raising=False)
    monkeypatch.delenv("ODAILY_LOCAL_MIXED_CRYPTO_THRESHOLD", raising=False)
    monkeypatch.delenv("ODAILY_LOCAL_MIXED_VERIFY_CRYPTO_LLM", raising=False)
    site = fetcher.get_site_registry()["business_wire"]
    repository = InMemoryNonMainstreamMediaRepository()
    repository.sync_sources([site])
    src = repository.list_sources()[0]
    repository.mark_source_seeded(src, [])

    llm_calls: list[str] = []
    local_calls: list[str] = []
    jury_calls: list[str] = []

    llm_targets = {
        "Metalpha Flagship Fund II Bitcoin": "crypto",
        "AMTD Digital subsidiary TGE appoints L'Officiel editor": "discard",
        "NVIDIA Crypto AI Chip Partnership": "ai",
        "LLM Verification Outage Probe": "error",
    }

    class VerifyClassifier:
        model = "odaily-deepseek-fast"

        def classify_fulltext(self, **kwargs):
            title = str(kwargs["title"])
            llm_calls.append(title)
            target = llm_targets[title]
            if target == "error":
                raise RuntimeError("llm timeout")
            return MixedClassificationResult(target=target, reason=f"verified:{target}")

    probs_by_title = {
        "Metalpha Flagship Fund II Bitcoin": 0.988,
        "AMTD Digital subsidiary TGE appoints L'Officiel editor": 0.978,
        "NVIDIA Crypto AI Chip Partnership": 0.650,
        "LLM Verification Outage Probe": 0.720,
        "Tejas Networks delivers optical transport": 0.163,
        "NVIDIA Announces Next-Gen Rubin GPU": 0.120,
        "NVIDIA Updates Campus Cafeteria Menu": 0.080,
        "Local Service Outage Probe": None,
    }

    def fake_predict(task_name: str, record: dict[str, object]):
        assert task_name == "alert_domain"
        title = str(record["title"])
        local_calls.append(title)
        p = probs_by_title[title]
        if p is None:
            return None
        return {
            "task": task_name,
            "model_version": "v1-test",
            "latency_ms": 9.5,
            "probs": {"crypto": p, "non_crypto": 1.0 - p, "market_analysis": 0.0},
        }

    def fake_jury(*, title: str, content: str, threshold: float):
        jury_calls.append(title)
        if "Rubin GPU" in title or "AI Chip" in title:
            return {
                "model_version": "equity-jury-v1",
                "heat": 0.84,
                "passed": True,
                "threshold": threshold,
                "votes": 3,
                "direction_hint": "positive",
                "jurors": {},
                "latency_ms": 50.0,
            }
        return {
            "model_version": "equity-jury-v1",
            "heat": 0.42,
            "passed": False,
            "threshold": threshold,
            "votes": 0,
            "direction_hint": "neutral",
            "jurors": {},
            "latency_ms": 48.0,
        }

    submitted_jobs: list[dict] = []

    class RecordingPipelineClient:
        def submit_job(self, **kwargs):
            submitted_jobs.append(kwargs)

    monkeypatch.setattr("packages.non_mainstream_media.worker.predict_local_classifier", fake_predict)
    monkeypatch.setattr("packages.non_mainstream_media.worker.score_equity_jury", fake_jury)
    worker = NonMainstreamMediaWorker(
        repository=repository,
        site_registry={site.site_key: site},
        pipeline_client=RecordingPipelineClient(),  # type: ignore[arg-type]
        mixed_classifier=VerifyClassifier(),
        enable_tv_sse=False,
    )
    worker.load_snapshot()
    now = datetime.now(UTC)

    def make_article(slug: str, title: str, content: str = "Body text.") -> ParsedArticle:
        url = f"https://markets.financialcontent.com/stocks/article/bizwire-2026-12-21-{slug}/"
        return ParsedArticle(source_item_id=url, canonical_url=url, title=title, content=content, published_at=now)

    # 0) Law-firm spam blocked BEFORE local classifier, LLM, and equity jury
    spam_art = make_article(
        "spam",
        "FRHC Stock Drop Investor Notice by BFA Law",
        "Leading securities law firm Bleichmar Fonti & Auld LLP announces an investigation into Freedom Holding Corp.",
    )
    assert worker.ingest_fast_wire_article("business_wire", spam_art) == "discard"
    assert ("business_wire", spam_art.canonical_url) in repository.seen
    # 1) Local Crypto (>= 0.55) + LLM confirms crypto -> normal Crypto pipeline (non_mainstream_media)
    assert worker.ingest_fast_wire_article("business_wire", make_article("meta", "Metalpha Flagship Fund II Bitcoin")) == "saved"
    # 2) Local Crypto (>= 0.55) false positive (TGE) + LLM rejects + unmatched 146 -> discarded
    assert worker.ingest_fast_wire_article("business_wire", make_article("tge", "AMTD Digital subsidiary TGE appoints L'Officiel editor")) == "discard"
    # 3) Local Crypto (>= 0.55) false positive mentioning 146 equity (NVDA) + LLM rejects -> routed to equity jury
    assert worker.ingest_fast_wire_article("business_wire", make_article("nvda-fp", "NVIDIA Crypto AI Chip Partnership")) == "saved"
    # 4) Local Crypto (>= 0.55) + LLM verification error -> error (not marked seen)
    llm_err_art = make_article("llm-err", "LLM Verification Outage Probe")
    assert worker.ingest_fast_wire_article("business_wire", llm_err_art) == "error"
    assert ("business_wire", llm_err_art.canonical_url) not in repository.seen
    # 5) Non-Crypto (< 0.55) & unmatched 146 equities -> directly discarded, no LLM, no jury
    assert worker.ingest_fast_wire_article("business_wire", make_article("tejas", "Tejas Networks delivers optical transport")) == "discard"
    # 6) Non-Crypto (< 0.55) & matched 146 equities & HEAT >= 0.75 -> direct publish (no LLM)
    assert worker.ingest_fast_wire_article("business_wire", make_article("nvda1", "NVIDIA Announces Next-Gen Rubin GPU")) == "saved"
    # 7) Non-Crypto (< 0.55) & matched 146 equities & HEAT < 0.75 -> directly discarded (no LLM)
    assert worker.ingest_fast_wire_article("business_wire", make_article("nvda2", "NVIDIA Updates Campus Cafeteria Menu")) == "discard"
    # 8) Local alert_domain unavailable in local mode -> error (not marked seen)
    outage_art = make_article("outage", "Local Service Outage Probe")
    assert worker.ingest_fast_wire_article("business_wire", outage_art) == "error"
    assert ("business_wire", outage_art.canonical_url) not in repository.seen

    assert "FRHC Stock Drop Investor Notice by BFA Law" not in local_calls
    assert llm_calls == [
        "Metalpha Flagship Fund II Bitcoin",
        "AMTD Digital subsidiary TGE appoints L'Officiel editor",
        "NVIDIA Crypto AI Chip Partnership",
        "LLM Verification Outage Probe",
    ]
    assert jury_calls == [
        "NVIDIA Crypto AI Chip Partnership",
        "NVIDIA Announces Next-Gen Rubin GPU",
        "NVIDIA Updates Campus Cafeteria Menu",
    ]
    assert len(repository.tasks) == 3
    assert repository.tasks[0]["source"] == "non_mainstream_media"
    assert repository.tasks[0]["metadata"]["classification_model"] == "odaily-deepseek-fast"
    assert repository.tasks[0]["metadata"]["classification_input_mode"] == "local_kd_local_llm_verified"
    assert repository.tasks[0]["metadata"]["mixed_crypto_llm_verify"]["target"] == "crypto"
    assert repository.tasks[0]["metadata"].get("equity_jury_direct_publish") is None

    assert repository.tasks[1]["source"] == "ai_source"
    assert repository.tasks[1]["metadata"]["equity_jury_direct_publish"] is True
    assert repository.tasks[1]["metadata"]["equity_jury"]["matched_tickers"] == ["NVDA"]
    assert repository.tasks[1]["metadata"]["mixed_crypto_llm_verify"]["target"] == "ai"

    assert repository.tasks[2]["source"] == "ai_source"
    assert repository.tasks[2]["metadata"]["equity_jury_direct_publish"] is True
    assert repository.tasks[2]["metadata"]["classification_model"] == "equity-jury-v1"
    assert repository.tasks[2]["metadata"]["equity_jury"]["matched_tickers"] == ["NVDA"]
    assert "mixed_crypto_llm_verify" not in repository.tasks[2]["metadata"]

    assert len(submitted_jobs) == 3
    assert "payload" not in submitted_jobs[0]
    assert submitted_jobs[1]["payload"] == {"priority_lane": "equity_fast"}
    assert submitted_jobs[2]["payload"] == {"priority_lane": "equity_fast"}


def test_mixed_source_verify_crypto_llm_can_be_disabled(monkeypatch):
    monkeypatch.setenv("ODAILY_EQUITY_JURY_MODE", "active")
    monkeypatch.setenv("ODAILY_LOCAL_CLASSIFIER_URL", "http://127.0.0.1:8788")
    monkeypatch.setenv("ODAILY_LOCAL_MIXED_VERIFY_CRYPTO_LLM", "false")
    site = fetcher.get_site_registry()["business_wire"]
    repository = InMemoryNonMainstreamMediaRepository()
    repository.sync_sources([site])
    src = repository.list_sources()[0]
    repository.mark_source_seeded(src, [])

    class NeverCalledClassifier:
        model = "odaily-deepseek-fast"

        def classify_fulltext(self, **kwargs):
            raise AssertionError("LLM verification must not run when disabled")

    monkeypatch.setattr(
        "packages.non_mainstream_media.worker.predict_local_classifier",
        lambda task_name, record: {
            "task": task_name,
            "model_version": "v1-test",
            "latency_ms": 5.0,
            "probs": {"crypto": 0.90, "non_crypto": 0.10, "market_analysis": 0.0},
        },
    )
    worker = NonMainstreamMediaWorker(
        repository=repository,
        site_registry={site.site_key: site},
        mixed_classifier=NeverCalledClassifier(),
        enable_tv_sse=False,
    )
    worker.load_snapshot()
    url = "https://markets.financialcontent.com/stocks/article/bizwire-2026-12-21-no-verify/"
    art = ParsedArticle(source_item_id=url, canonical_url=url, title="Crypto test", content="Body.", published_at=datetime.now(UTC))
    assert worker.ingest_fast_wire_article("business_wire", art) == "saved"
    assert repository.tasks[0]["source"] == "non_mainstream_media"
    assert repository.tasks[0]["metadata"]["classification_model"] == "local-kd:v1-test:alert_domain"
    assert repository.tasks[0]["metadata"]["classification_input_mode"] == "local_kd_local"


def test_mixed_source_writer_routes_to_deepseek_fast_no_thinking():
    from types import SimpleNamespace
    from packages.common.config import XProcessingSettings
    from packages.x_processing.worker import resolve_writer_model, resolve_writer_reasoning_effort

    settings = XProcessingSettings(
        writer_model="odaily-deepseek-auditor",
        writer_reasoning_effort="max",
        media_writer_reasoning_effort="high",
    )
    mixed_crypto_task = SimpleNamespace(
        source="non_mainstream_media",
        metadata={"origin_source_group": "mixed_source", "site_key": "prnewswire_global"},
    )
    mixed_equity_task = SimpleNamespace(
        source="ai_source",
        metadata={"site_key": "business_wire", "equity_jury_direct_publish": True},
    )
    crypto_media_task = SimpleNamespace(
        source="non_mainstream_media",
        metadata={"source_group": "external_media", "site_key": "coindesk"},
    )
    x_task = SimpleNamespace(source="x", metadata={})

    assert resolve_writer_model(mixed_crypto_task, settings) == "odaily-deepseek-fast"
    assert resolve_writer_reasoning_effort(mixed_crypto_task, settings) == "none"

    assert resolve_writer_model(mixed_equity_task, settings) == "odaily-deepseek-fast"
    assert resolve_writer_reasoning_effort(mixed_equity_task, settings) == "none"

    assert resolve_writer_model(crypto_media_task, settings) == "odaily-deepseek-auditor"
    assert resolve_writer_reasoning_effort(crypto_media_task, settings) == "high"

    assert resolve_writer_model(x_task, settings) == "odaily-deepseek-auditor"
    assert resolve_writer_reasoning_effort(x_task, settings) == "max"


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
