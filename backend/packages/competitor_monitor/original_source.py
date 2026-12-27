from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit, urlunsplit

from packages.common.freshness import evaluate_source_freshness
from packages.common.source_exclusions import SourceExclusionMatcher
from packages.common.urls import extract_x_status_ref
from packages.non_mainstream_media.fetcher import (
    GLOBENEWSWIRE_BASE_URL,
    SITE_REGISTRY,
    fetch_article,
    is_businessinsider_article_url,
    is_coindesk_article_url,
    is_ctee_article_url,
    is_etnews_article_url,
    is_globenewswire_release_url,
    is_hankyung_article_url,
    is_news_bitcoin_article_url,
    is_prnewswire_apac_release_url,
    is_prnewswire_global_release_url,
    is_treasury_press_release_url,
    is_zdnet_korea_article_url,
    normalize_ctee_url,
    normalize_etnews_url,
    normalize_hankyung_url,
    normalize_thelec_url,
    normalize_url,
    normalize_zdnet_korea_url,
)
from packages.non_mainstream_media.models import (
    DiscoveredPage,
    SOURCE_GROUP_AI_SOURCE,
    SiteDefinition,
    TASK_SOURCE_AI_SOURCE,
    TASK_SOURCE_EXTERNAL_MEDIA,
)
from packages.non_mainstream_media.repository import source_group_label
from packages.x_capture.client import (
    FXTwitterClient,
    _text,
    has_context_reference,
    is_link_only_candidate,
)
from packages.x_capture.models import TweetCandidate, XCaptureAccount
from packages.x_capture.naming import choose_effective_author_name

from .fetchers import NewsflashItem
from .repository import parse_datetime


UPGRADED_TASK_SOURCES = frozenset({"x", TASK_SOURCE_EXTERNAL_MEDIA, TASK_SOURCE_AI_SOURCE})

_COINTELEGRAPH_EXCLUDED_EXACT_PATHS = frozenset({
    "/",
    "/news",
    "/markets",
    "/prices",
    "/learn",
    "/podcasts",
    "/video",
    "/sponsored",
})
_COINTELEGRAPH_EXCLUDED_PREFIXES = (
    "/category",
    "/tags",
    "/tag",
    "/authors",
    "/author",
    "/podcasts",
    "/video",
    "/markets",
    "/prices",
    "/learn",
    "/sponsored",
)
_DECRYPT_ARTICLE_PATH_RE = re.compile(r"^/\d{4,}/[^/]+")
_TETHER_NEWS_PATH_RE = re.compile(r"^/news/[^/]+/?$", re.IGNORECASE)
_A16Z_POST_PATH_RE = re.compile(r"^/posts/(?:article/)?[^/]+/?$", re.IGNORECASE)
_HK01_ARTICLE_PATH_RE = re.compile(r"/\d{6,}(?:/|$)")
_THELEC_ARTICLE_PATH_RE = re.compile(r"^/news/articleview\.html$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class OriginalSourceTarget:
    kind: str  # "x" | "media"
    task_source: str
    url: str
    username: str | None = None
    tweet_id: str | None = None
    site: SiteDefinition | None = None

    @property
    def expected_task_key(self) -> tuple[str, str] | None:
        if self.kind == "x" and self.tweet_id:
            return ("x", self.tweet_id)
        if self.kind == "media":
            return (self.task_source, self.url)
        return None


@dataclass(frozen=True, slots=True)
class OriginalSourceResolution:
    status: str  # "upgraded" | "fallback" | "expired" | "excluded" | "already_exists"
    item: NewsflashItem | None = None
    reason: str | None = None
    target: OriginalSourceTarget | None = None


def match_supported_media_site(url: str | None) -> tuple[SiteDefinition, str] | None:
    """Match an external URL to a directly fetchable non_mainstream_media site (A + B)."""
    if not url:
        return None
    raw = str(url).strip()
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    normalized = normalize_url(raw)
    parsed_norm = urlsplit(normalized)
    host = (parsed_norm.hostname or "").casefold()
    host_bare = host.removeprefix("www.")
    path = (parsed_norm.path or "/").rstrip("/") or "/"
    path_lower = path.casefold()

    # Explicitly unsupported / alert-only / proxy-dependent sites (C):
    # theblock.co, ft.com, wsj.com, forbes.com, bloomberg.com, fortune.com,
    # businesswire.com, markets.financialcontent.com -> return None.

    # --- Group A: Crypto media ---
    if is_coindesk_article_url(normalized):
        return SITE_REGISTRY["coindesk"], normalized
    if host_bare == "cointelegraph.com":
        if path_lower not in _COINTELEGRAPH_EXCLUDED_EXACT_PATHS and not any(
            path_lower == prefix or path_lower.startswith(f"{prefix}/")
            for prefix in _COINTELEGRAPH_EXCLUDED_PREFIXES
        ):
            return SITE_REGISTRY["cointelegraph"], normalized
        return None
    if host_bare == "decrypt.co":
        if _DECRYPT_ARTICLE_PATH_RE.match(path):
            return SITE_REGISTRY["decrypt"], normalized
        return None
    if is_news_bitcoin_article_url(normalized):
        return SITE_REGISTRY["news_bitcoin"], normalized
    if host_bare == "tether.io":
        if _TETHER_NEWS_PATH_RE.match(path_lower):
            return SITE_REGISTRY["tether_news"], normalized
        return None
    if host_bare == "a16zcrypto.com":
        if _A16Z_POST_PATH_RE.match(path_lower):
            return SITE_REGISTRY["a16z_crypto_posts"], normalized
        return None
    if host_bare == "hk01.com":
        if _HK01_ARTICLE_PATH_RE.search(path):
            return SITE_REGISTRY["hk01_virtual_assets"], normalized
        return None

    # --- Group B: Wire / TradFi / AI media ---
    if is_businessinsider_article_url(normalized):
        return SITE_REGISTRY["businessinsider_latest"], normalized
    if is_treasury_press_release_url(normalized):
        return SITE_REGISTRY["treasury_press_releases"], normalized
    if is_prnewswire_apac_release_url(normalized):
        return SITE_REGISTRY["prnewswire_apac"], normalized.rstrip("/")
    if is_prnewswire_global_release_url(normalized):
        return SITE_REGISTRY["prnewswire_global"], normalized.rstrip("/")
    if host_bare == "globenewswire.com" or host == "rss.globenewswire.com":
        gnw_path = parsed_norm.path.rstrip("/")
        gnw_host = "rss.globenewswire.com" if host == "rss.globenewswire.com" else "www.globenewswire.com"
        gnw_check = urlunsplit(("https", gnw_host, gnw_path, "", ""))
        if is_globenewswire_release_url(gnw_check):
            return SITE_REGISTRY["globenewswire"], GLOBENEWSWIRE_BASE_URL + gnw_path
        return None
    if host_bare == "thelec.net":
        thelec_url = normalize_thelec_url(raw)
        thelec_parsed = urlsplit(thelec_url)
        idxno = parse_qs(thelec_parsed.query).get("idxno", [])
        if _THELEC_ARTICLE_PATH_RE.match(thelec_parsed.path.rstrip("/").casefold()) and idxno and idxno[0].isdigit():
            return SITE_REGISTRY["thelec_china"], thelec_url
        return None
    if host_bare.endswith("etnews.com"):
        etnews_url = normalize_etnews_url(raw)
        if is_etnews_article_url(etnews_url):
            return SITE_REGISTRY["etnews_electronics"], etnews_url
        return None
    if host_bare.endswith("zdnet.co.kr"):
        zdnet_url = normalize_zdnet_korea_url(raw)
        if is_zdnet_korea_article_url(zdnet_url):
            return SITE_REGISTRY["zdnet_korea_semiconductor"], zdnet_url
        return None
    if host_bare.endswith("ctee.com.tw"):
        ctee_url = normalize_ctee_url(raw)
        if is_ctee_article_url(ctee_url):
            return SITE_REGISTRY["ctee_semiconductor"], ctee_url
        return None
    if host_bare.endswith("hankyung.com"):
        hankyung_url = normalize_hankyung_url(raw)
        if is_hankyung_article_url(hankyung_url):
            return SITE_REGISTRY["hankyung_premium9"], hankyung_url
        return None
    return None


def classify_original_source_url(url: str | None) -> OriginalSourceTarget | None:
    if not url:
        return None
    x_ref = extract_x_status_ref(url)
    if x_ref is not None:
        username, tweet_id = x_ref
        return OriginalSourceTarget(
            kind="x",
            task_source="x",
            url=f"https://x.com/{username}/status/{tweet_id}",
            username=username,
            tweet_id=tweet_id,
        )
    matched = match_supported_media_site(url)
    if matched is None:
        return None
    site, normalized_url = matched
    task_source = TASK_SOURCE_AI_SOURCE if site.source_group == SOURCE_GROUP_AI_SOURCE else TASK_SOURCE_EXTERNAL_MEDIA
    return OriginalSourceTarget(
        kind="media",
        task_source=task_source,
        url=normalized_url,
        site=site,
    )


def _competitor_discovery_meta(item: NewsflashItem) -> dict[str, Any]:
    return {
        "source": item.source,
        "source_item_id": item.source_item_id,
        "competitor_title": item.exclusion_title or item.title,
        "competitor_published_at": item.published_at,
        "original_url_raw": item.source_url,
    }


def _default_x_account_lookup(username: str) -> XCaptureAccount | None:
    try:
        from packages.x_capture.repository import create_x_capture_repository

        repo = create_x_capture_repository()
        return repo.get_account_by_username(username)
    except Exception:
        return None


class CompetitorOriginalSourceResolver:
    def __init__(
        self,
        *,
        timeout_seconds: float,
        freshness_window_seconds: int,
        exclusion_matcher: SourceExclusionMatcher | None = None,
        x_client: FXTwitterClient | None = None,
        x_account_lookup: Callable[[str], XCaptureAccount | None] | None = None,
        media_article_fetcher: Callable[..., Any] = fetch_article,
    ) -> None:
        self.timeout_seconds = float(timeout_seconds)
        self.freshness_window_seconds = int(freshness_window_seconds)
        self.exclusion_matcher = exclusion_matcher
        self._x_client = x_client
        self._x_account_lookup = x_account_lookup if x_account_lookup is not None else _default_x_account_lookup
        self._media_article_fetcher = media_article_fetcher

    def _get_x_client(self) -> FXTwitterClient:
        if self._x_client is None:
            self._x_client = FXTwitterClient(timeout_seconds=min(self.timeout_seconds, 20.0))
        return self._x_client

    def resolve(
        self,
        item: NewsflashItem,
        *,
        reference_time: datetime | None = None,
    ) -> OriginalSourceResolution:
        target = classify_original_source_url(item.source_url)
        if target is None:
            return OriginalSourceResolution(status="fallback", item=item, reason="no_supported_original_url")
        try:
            if target.kind == "x":
                upgraded = self._fetch_x_item(item, target)
            else:
                upgraded = self._fetch_media_item(item, target)
        except Exception as exc:
            print(
                "[odaily] competitor original source fetch failed; fallback=competitor "
                f"source={item.source} source_item_id={item.source_item_id} "
                f"target={target.kind} url={target.url} error={type(exc).__name__}: {str(exc)[:240]}"
            )
            return OriginalSourceResolution(
                status="fallback",
                item=item,
                reason=f"fetch_failed:{type(exc).__name__}",
                target=target,
            )

        original_published_at = parse_datetime(upgraded.published_at)
        freshness = evaluate_source_freshness(
            original_published_at,
            reference_time=reference_time,
            window_seconds=self.freshness_window_seconds,
        )
        if not freshness.is_fresh:
            delay = int(freshness.delay_seconds) if freshness.delay_seconds is not None else "-"
            published = freshness.published_at.isoformat() if freshness.published_at else "-"
            print(
                "[odaily] competitor original source expired; action=discard "
                f"source={item.source} source_item_id={item.source_item_id} "
                f"target_source={upgraded.source} target_id={upgraded.source_item_id} "
                f"original_published_at={published} delay_seconds={delay} "
                f"window_seconds={freshness.window_seconds}"
            )
            return OriginalSourceResolution(
                status="expired",
                item=None,
                reason=freshness.reason,
                target=target,
            )

        if self._is_target_excluded(upgraded):
            return OriginalSourceResolution(
                status="excluded",
                item=None,
                reason="target_source_excluded",
                target=target,
            )

        return OriginalSourceResolution(
            status="upgraded",
            item=upgraded,
            reason="fetched_original",
            target=target,
        )

    def _fetch_x_item(self, competitor_item: NewsflashItem, target: OriginalSourceTarget) -> NewsflashItem:
        if not target.tweet_id:
            raise ValueError("missing X tweet_id")
        username_hint = target.username or "i"
        client = self._get_x_client()
        detail = client.fetch_detail(username_hint, target.tweet_id)
        if not isinstance(detail, dict) or not detail:
            raise ValueError("FXTwitter returned empty tweet detail")
        author = detail.get("author") if isinstance(detail.get("author"), dict) else {}
        real_username = str(author.get("screen_name") or ("" if username_hint == "i" else username_hint)).strip().lstrip("@")
        if not real_username:
            raise ValueError("FXTwitter detail missing author.screen_name")
        display_name = str(author.get("name") or real_username).strip()
        raw_text = _text(detail.get("text") or detail.get("raw_text"))
        candidate = TweetCandidate(
            tweet_id=target.tweet_id,
            author_username=real_username,
            author_display_name=display_name,
            text=raw_text,
            created_at_raw=str(detail.get("created_at") or ""),
            source="fxtwitter",
            raw_payload=detail,
        )
        context_chain: list[dict[str, Any]] = []
        context_raw_layers: list[dict[str, Any]] = []
        context_chain_status = "complete"
        context_chain_error = None
        if has_context_reference(detail):
            context_chain, context_chain_status, context_chain_error = client.collect_context_chain(
                detail,
                root_id=target.tweet_id,
                author_hint=real_username,
                raw_layers=context_raw_layers,
            )
        record = client.build_record(
            real_username,
            candidate,
            detail=detail,
            context_chain=context_chain,
            context_chain_status=context_chain_status,
            context_chain_error=context_chain_error,
            context_raw_layers=context_raw_layers,
        )
        if not record.text.strip():
            raise ValueError("X tweet has empty text and no article")
        if is_link_only_candidate(
            TweetCandidate(
                tweet_id=record.tweet_id,
                author_username=record.author_username,
                author_display_name=record.author_display_name,
                text=record.text,
                media_urls=list(record.media_urls),
                raw_payload=detail,
            )
        ):
            raise ValueError("X tweet is link-only without news facts")
        if not record.created_at:
            raise ValueError("X tweet missing created_at")

        account = self._x_account_lookup(record.author_username)
        effective_author_name = choose_effective_author_name(
            write_name=account.write_name if account else None,
            author_display_name=record.author_display_name,
            author_username=record.author_username,
        ) or record.author_display_name or record.author_username
        discovery_meta = _competitor_discovery_meta(competitor_item)
        metadata: dict[str, Any] = {
            **record.metadata,
            "platform": record.platform,
            "author_username": record.author_username,
            "author_display_name": record.author_display_name,
            "effective_author_name": effective_author_name,
            "x_account_is_ai_source": bool(account.is_ai_source) if account is not None else False,
            "created_at": record.created_at,
            "reply_count": record.reply_count,
            "retweet_count": record.retweet_count,
            "like_count": record.like_count,
            "bookmark_count": record.bookmark_count,
            "view_count": record.view_count,
            "media_urls": record.media_urls,
            "source_kind": "x",
            "discovery_mode": "competitor_original_link",
            "discovered_via_competitor": discovery_meta,
        }
        if account is not None:
            metadata["account_id"] = account.id
            metadata["account_username"] = account.username
        raw_payload: dict[str, Any] = {
            "platform": record.platform,
            "tweet_id": record.tweet_id,
            "url": record.url,
            "text": record.text,
            "metadata": metadata,
            "raw_payload": record.raw_payload,
            "discovered_via_competitor": discovery_meta,
        }
        return NewsflashItem(
            source="x",
            source_item_id=record.tweet_id,
            title=f"@{record.author_username}: {record.text[:80]}",
            content=record.text,
            source_url=record.url,
            published_at=record.created_at,
            raw_payload=raw_payload,
            metadata=metadata,
            exclusion_title=record.text,
            exclusion_content=record.text,
        )

    def _fetch_media_item(self, competitor_item: NewsflashItem, target: OriginalSourceTarget) -> NewsflashItem:
        if target.site is None:
            raise ValueError("missing media site definition")
        page = DiscoveredPage(source_item_id=target.url, detail_url=target.url)
        article = self._media_article_fetcher(
            target.site,
            page,
            timeout_seconds=min(self.timeout_seconds, 30.0),
            max_attempts=1,
            backoff_seconds=0.0,
        )
        if not getattr(article, "content", None) or not str(article.content).strip():
            raise ValueError("media article content is empty")
        if getattr(article, "published_at", None) is None:
            raise ValueError("media article missing published_at")
        discovery_meta = _competitor_discovery_meta(competitor_item)
        task_source = target.task_source
        metadata: dict[str, Any] = {
            **(article.metadata or {}),
            "site_key": target.site.site_key,
            "site_display_name": target.site.display_name,
            "capture_method": target.site.capture_method,
            "pipeline_mode": "write_flow",
            "source_group": target.site.source_group,
            "discovery_mode": "competitor_original_link",
            "source_label": source_group_label(target.site.source_group),
            "content_format": article.content_format,
            "author_names": article.author_names,
            "tags": article.tags,
            "categories": article.categories,
            "excerpt": article.excerpt,
            "canonical_url": article.canonical_url,
            "source_kind": task_source,
            "discovered_via_competitor": discovery_meta,
        }
        raw_payload: dict[str, Any] = {
            **(article.raw_payload or {}),
            "discovered_via_competitor": discovery_meta,
        }
        return NewsflashItem(
            source=task_source,
            source_item_id=article.canonical_url,
            title=article.title,
            content=article.content,
            source_url=article.canonical_url,
            published_at=article.published_at.isoformat(),
            raw_payload=raw_payload,
            metadata=metadata,
            exclusion_title=article.title,
            exclusion_content=f"{article.excerpt or ''}\n{article.content}".strip(),
        )

    def _is_target_excluded(self, item: NewsflashItem) -> bool:
        if self.exclusion_matcher is None:
            return False
        if item.source == "x":
            scopes = ["x"]
            if item.metadata.get("x_account_is_ai_source"):
                scopes.append("ai_source")
            return self.exclusion_matcher.is_excluded(
                scopes=scopes,
                title_texts=[item.exclusion_title or item.content],
            )
        scope = "ai_source" if item.source == TASK_SOURCE_AI_SOURCE else "crypto_source"
        return self.exclusion_matcher.is_excluded(
            scopes=[scope],
            title_texts=[item.exclusion_title or item.title],
            body_texts=[item.exclusion_content or item.content],
        )
