"""Free full text lookups. Cache shared discovery responses for one polling round."""
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup

from .models import DiscoveredPage, ParsedArticle

SITES = {"fortune_crypto", "bloomberg_news"}
SWISS = "https://www.swissinfo.ch/eng/bloomberg/"
FORTUNE = "https://fortune.com/feed/"


def _title(value: str) -> str:
    return " ".join(value.casefold().replace("’", "'").split())


def _fortune_path(url: str) -> str | None:
    parts = urlsplit(url)
    if parts.hostname in {"fortune.com", "www.fortune.com"} and parts.path.strip("/"):
        return parts.path.rstrip("/")
    return None


def old_fortune_url(url: str) -> bool:
    # Fortune discovery has no timestamp. Allow for the publisher's local date.
    path = _fortune_path(url) or ""
    try:
        day = datetime.strptime(path[:11], "/%Y/%m/%d").date()
    except ValueError:
        return False
    return day < datetime.now(UTC).date() - timedelta(days=1)


class PublicTextLookup:
    def __init__(self, fetch, timeout_seconds: float):
        self.fetch = fetch
        self.timeout = min(timeout_seconds, 4.0)
        self.responses: dict[str, str] = {}
        self.errors: dict[str, str] = {}

    def read(self, url: str) -> str:
        if url not in self.responses:
            try:
                self.responses[url] = self.fetch(url, timeout_seconds=self.timeout, max_attempts=1)
            except Exception as exc:
                self.errors[url] = type(exc).__name__
                self.responses[url] = ""
        return self.responses[url]

    def lookup(self, key: str, page: DiscoveredPage) -> ParsedArticle | None:
        if key == "fortune_crypto":
            return self.fortune(page)
        if key == "bloomberg_news":
            return self.bloomberg(page)
        raise ValueError(key)

    def fortune(self, page):
        path = _fortune_path(page.detail_url)
        if not path:
            return None
        for url in (FORTUNE, "https://fortune.com/feed/fortune-feeds/?id=3230629&paged=2"):
            payload = self.read(url)
            if not payload:
                break
            try:
                items = ET.fromstring(payload).findall("./channel/item")
            except ET.ParseError:
                self.errors[url] = "invalid RSS"
                break
            for item in items:
                if path != _fortune_path(item.findtext("link") or ""):
                    continue
                try:
                    published = parsedate_to_datetime(item.findtext("pubDate") or "")
                except (ValueError, TypeError, OverflowError):
                    return None
                body = BeautifulSoup(item.findtext("{*}encoded") or "", "html.parser")
                for node in body.select("aside, footer, form, script, style, figure"):
                    node.decompose()
                return _article(page, item.findtext("title") or page.title, published,
                                body.select("p, h2, h3, li"), url, "fortune_rss")
        return None

    def bloomberg(self, page):
        if not page.title or not page.published_at or not page.published_at.tzinfo:
            return None
        listing = BeautifulSoup(self.read(SWISS), "html.parser")
        links = {a["href"] for a in listing.select("main a[href]")
                 if re.fullmatch(r"https://www\.swissinfo\.ch/eng/[^/?#]+/\d+/?", a["href"])
                 and _title(a.get_text(" ", strip=True).removeprefix("Read more:")) == _title(page.title)}
        if len(links) != 1:
            return None
        url = links.pop()
        article = BeautifulSoup(self.read(url), "html.parser")
        stamp = article.select_one("time[datetime]")
        if not stamp or not article.h1 or _title(article.h1.get_text(strip=True)) != _title(page.title):
            return None
        try:
            published = datetime.fromisoformat(stamp["datetime"].replace("Z", "+00:00"))
        except ValueError:
            return None
        if not published.tzinfo or abs((published - page.published_at).total_seconds()) > 3600:
            return None
        nodes = article.select(".article-main > p, .article-main > h2, .article-main > ul > li")
        if not nodes or not nodes[0].get_text(strip=True).startswith("(Bloomberg)"):
            return None
        if not re.search(r"©\s*\d{4}\s+Bloomberg", nodes[-1].get_text(strip=True)):
            return None
        return _article(page, page.title, page.published_at, nodes[:-1], url, "swissinfo")


def _article(page, title, published, nodes, url, channel):
    text = "\n\n".join(n.get_text(" ", strip=True) for n in nodes)
    if not title or not published.tzinfo or len(nodes) < 3 or len(text) < 800:
        return None
    if re.search(r"subscribe to (?:continue|read)|continue reading on|sign in to read", text, re.I):
        return None
    return ParsedArticle(
        source_item_id=page.source_item_id, canonical_url=page.detail_url,
        title=title, published_at=published, content=text, excerpt=page.excerpt,
        content_format="text", metadata={"fulltext_channel": channel, "fulltext_url": url},
    )
