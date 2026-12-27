from __future__ import annotations

import hashlib
import html
import re
from urllib.parse import urlparse
from dataclasses import dataclass, field
from typing import Any

import requests
from packages.common.text import normalize_inline_text, normalize_multiline_text
from packages.common.urls import is_external_url

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/json,*/*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

BRAND_PATTERNS = [
    r"BlockBeats\s*消息[，,]\s*\d{1,2}\s*月\s*\d{1,2}\s*日[，,]\s*",
    r"PANews\s*\d{1,2}\s*月\s*\d{1,2}\s*日消息[，,]\s*",
    r"金色财经报道[，,]?\s*(\d{1,2}\s*月\s*\d{1,2}\s*日[，,])?\s*",
    r"Odaily\s*星球日报讯\s*",
]
COMPETITOR_BRAND_WORDS = ["律动", "BlockBeats", "PANews", "金色财经"]
ODAILY_BRAND_WORDS = ["Odaily 星球日报讯", "Odaily星球日报讯"]
UI_JUNK_TOKENS = frozenset(
    {
        "原文链接",
        "微信扫码",
        "分享划过弹出",
        "复制链接",
        "转发到微博",
        "重要快讯",
        "点赞",
        "收藏",
    }
)
BLOCKBEATS_HOST_MARKERS = ("theblockbeats.info", "blockbeats.info")
PANEWS_HOST_MARKERS = ("panewslab.com",)
PANEWS_ORIGINAL_LINK_KEYS = ("originalLink", "original_link", "sourceUrl", "source_url")
BLOCKBEATS_ORIGINAL_LINK_KEYS = (
    "source_url",
    "sourceUrl",
    "original_url",
    "originalUrl",
    "origin_url",
    "originUrl",
    "original_link",
    "originalLink",
    "source_link",
    "sourceLink",
    "reference_url",
    "referenceUrl",
    "external_url",
    "externalUrl",
    "jump_url",
    "jumpUrl",
    "link",
    "url",
)


class BlockbeatsQuotaError(RuntimeError):
    def __init__(self, message: str, *, payload: Any = None) -> None:
        super().__init__(message)
        self.payload = payload


@dataclass(frozen=True, slots=True)
class NewsflashItem:
    source: str
    source_item_id: str
    title: str
    content: str
    source_url: str | None = None
    published_at: str | None = None
    raw_payload: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    exclusion_title: str | None = None
    exclusion_content: str | None = None

    def __post_init__(self) -> None:
        normalized_title = normalize_inline_text(self.title)
        normalized_content = normalize_multiline_text(self.content)
        object.__setattr__(self, "source_item_id", normalize_inline_text(self.source_item_id))
        object.__setattr__(self, "title", normalized_title)
        object.__setattr__(self, "content", normalized_content)
        object.__setattr__(self, "source_url", normalize_inline_text(self.source_url) or None if self.source_url else None)
        object.__setattr__(self, "exclusion_title", normalize_inline_text(self.exclusion_title) if self.exclusion_title is not None else normalized_title)
        object.__setattr__(self, "exclusion_content", normalize_multiline_text(self.exclusion_content) if self.exclusion_content is not None else normalized_content)


def strip_html(text: str, *, preserve_paragraph_breaks: bool = False) -> str:
    value = html.unescape(text or "")
    if preserve_paragraph_breaks:
        value = re.sub(r"<br\s*/?>", "\n", value, flags=re.IGNORECASE)
        value = re.sub(r"</p\s*>", "\n", value, flags=re.IGNORECASE)
        value = re.sub(r"<p\b[^>]*>", "", value, flags=re.IGNORECASE)
    return re.sub(r"<[^>]+>", "", value).strip()


def clean_text(text: str, *, preserve_paragraph_breaks: bool = False) -> str:
    if preserve_paragraph_breaks:
        lines = [re.sub(r"\s+", " ", line).strip() for line in (text or "").splitlines()]
        return "\n".join(line for line in lines if line).strip()
    return re.sub(r"\s+", " ", text or "").strip()


def strip_ui_junk_lines(text: str, *, preserve_paragraph_breaks: bool = False) -> str:
    """Drop standalone UI button lines without stripping substrings from normal prose."""
    kept_lines: list[str] = []
    for line in (text or "").splitlines():
        normalized = re.sub(r"\s+", " ", line).strip()
        if not normalized:
            continue
        if all(token in UI_JUNK_TOKENS for token in normalized.split()):
            continue
        kept_lines.append(normalized)
    if preserve_paragraph_breaks:
        return "\n".join(kept_lines).strip()
    return " ".join(kept_lines).strip()


def clean_scraped_html_text(text: str, *, preserve_paragraph_breaks: bool = False) -> str:
    """Clean full-page scraped HTML by normalizing whitespace and dropping standalone UI junk lines."""
    stripped = strip_html(text, preserve_paragraph_breaks=True)
    return strip_ui_junk_lines(stripped, preserve_paragraph_breaks=preserve_paragraph_breaks)


def remove_media_prefix(text: str, *, preserve_paragraph_breaks: bool = False) -> str:
    value = clean_text(strip_html(text, preserve_paragraph_breaks=preserve_paragraph_breaks), preserve_paragraph_breaks=preserve_paragraph_breaks)
    for pattern in BRAND_PATTERNS:
        value = re.sub(rf"^{pattern}", "", value, flags=re.IGNORECASE).strip()
    value = re.sub(r"^据[^，,]{2,20}(报道|监测|数据|消息)[，,]\s*", "", value).strip()
    return value


def scrub_competitor_brands(text: str, *, preserve_paragraph_breaks: bool = False) -> str:
    value = remove_media_prefix(text, preserve_paragraph_breaks=preserve_paragraph_breaks)
    for word in COMPETITOR_BRAND_WORDS:
        value = value.replace(word, "")
    return clean_text(value, preserve_paragraph_breaks=preserve_paragraph_breaks)


def normalize_item_content(title: str, content: str, *, preserve_paragraph_breaks: bool = False) -> str:
    value = clean_text(strip_html(content, preserve_paragraph_breaks=preserve_paragraph_breaks), preserve_paragraph_breaks=preserve_paragraph_breaks)
    if title and value.startswith(title):
        value = value[len(title):].strip()
    if title and value.startswith(f"【{title}】"):
        value = value[len(title) + 2:].strip()
    value = scrub_competitor_brands(value, preserve_paragraph_breaks=preserve_paragraph_breaks)
    return value or scrub_competitor_brands(title, preserve_paragraph_breaks=preserve_paragraph_breaks)


def normalize_odaily_content(title: str, content: str, *, preserve_paragraph_breaks: bool = True) -> str:
    """Normalize structured Odaily JSON API content without UI-junk or competitor-brand deletion."""
    value = clean_text(
        strip_html(content, preserve_paragraph_breaks=preserve_paragraph_breaks),
        preserve_paragraph_breaks=preserve_paragraph_breaks,
    )
    normalized_title = clean_text(title)
    if normalized_title and value.startswith(normalized_title):
        value = value[len(normalized_title):].strip()
    if normalized_title and value.startswith(f"【{normalized_title}】"):
        value = value[len(normalized_title) + 2:].strip()
    value = remove_odaily_prefix(value, preserve_paragraph_breaks=preserve_paragraph_breaks)
    return value or normalized_title


def stable_id(*parts: str) -> str:
    return hashlib.sha256(":".join(parts).encode("utf-8")).hexdigest()[:16]


def fetch_blockbeats(*, api_key: str | None, timeout_seconds: float) -> list[NewsflashItem]:
    if not api_key:
        raise RuntimeError("Missing BLOCKBEATS_API_KEY")
    headers = dict(HEADERS)
    headers["api-key"] = api_key
    response = requests.get(
        "https://api-pro.theblockbeats.info/v1/newsflash",
        params={"page": 1, "size": 50, "lang": "cn"},
        headers=headers,
        timeout=timeout_seconds,
    )
    payload = _parse_response_payload(response)
    if response.status_code == 429 or _is_blockbeats_quota_payload(payload):
        raise BlockbeatsQuotaError(_blockbeats_error_message(payload, fallback=f"HTTP {response.status_code}"), payload=payload)
    response.raise_for_status()
    news_list = _extract_list(payload)
    items: list[NewsflashItem] = []
    for news in news_list:
        raw_title = str(news.get("title") or news.get("name") or "").strip()
        if not raw_title:
            continue
        source_id = str(news.get("id") or news.get("flash_id") or news.get("newsflash_id") or stable_id("blockbeats", raw_title))
        raw_content = str(news.get("content") or news.get("description") or news.get("summary") or raw_title)
        content = normalize_item_content(raw_title, raw_content)
        published_at = str(news.get("create_time") or news.get("created_at") or news.get("publish_time") or news.get("published_at") or "")
        source_url = extract_blockbeats_original_link(news)
        items.append(NewsflashItem("blockbeats", source_id, scrub_competitor_brands(raw_title), content, source_url, published_at, news, exclusion_title=raw_title, exclusion_content=raw_content))
    return items


def extract_blockbeats_original_link(news: dict[str, Any]) -> str | None:
    for key in BLOCKBEATS_ORIGINAL_LINK_KEYS:
        value = str(news.get(key) or "").strip()
        if is_external_original_link(value, blocked_host_markers=BLOCKBEATS_HOST_MARKERS):
            return value
    return None


def is_external_original_link(value: str | None, *, blocked_host_markers: tuple[str, ...]) -> bool:
    return is_external_url(value, blocked_host_markers=blocked_host_markers)


def extract_panews_original_link(news: dict[str, Any]) -> str | None:
    for key in PANEWS_ORIGINAL_LINK_KEYS:
        value = str(news.get(key) or "").strip()
        if is_external_original_link(value, blocked_host_markers=PANEWS_HOST_MARKERS):
            return value
    return None


def fetch_panews_article_detail(
    article_id: str,
    *,
    session: requests.Session | None = None,
    timeout_seconds: float,
) -> dict[str, Any]:
    getter = session.get if session is not None else requests.get
    response = getter(
        f"https://universal-api.panewslab.com/articles/{article_id}",
        headers=HEADERS,
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    payload = response.json()
    return payload if isinstance(payload, dict) else {}


def _parse_response_payload(response: requests.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return response.text[:2000]


def _is_blockbeats_quota_payload(payload: Any) -> bool:
    text = _blockbeats_error_message(payload, fallback="")
    if not text:
        return False
    normalized = text.lower()
    return any(
        token in normalized
        for token in (
            "quota",
            "insufficient",
            "exceed",
            "exceeded",
            "limit",
            "rate limit",
            "too many requests",
            "余额不足",
            "额度不足",
            "次数不足",
            "已用完",
            "超出",
            "超过",
        )
    )


def _blockbeats_error_message(payload: Any, *, fallback: str) -> str:
    if isinstance(payload, dict):
        parts = []
        for key in ("code", "status", "message", "msg", "error", "err_msg", "errmsg", "detail"):
            value = payload.get(key)
            if value not in (None, ""):
                parts.append(str(value))
        return " ".join(parts) or fallback
    text = str(payload or "").strip()
    return text or fallback


def fetch_panews(
    *,
    timeout_seconds: float,
    detail_cache: dict[str, dict[str, Any]] | None = None,
    fetch_details: bool = True,
) -> list[NewsflashItem]:
    with requests.Session() as session:
        response = requests.get(
            "https://universal-api.panewslab.com/articles",
            params={"type": "NEWS", "isShowInList": "true", "take": 50, "skip": 0},
            headers=HEADERS,
            timeout=timeout_seconds,
        )
        response.raise_for_status()
        payload = response.json()
        news_list = payload if isinstance(payload, list) else payload.get("data", [])
        items: list[NewsflashItem] = []
        for news in news_list:
            if not isinstance(news, dict):
                continue
            raw_title = str(news.get("title") or "").strip()
            if not raw_title:
                continue
            source_id = str(news.get("articleId") or news.get("id") or stable_id("panews", raw_title))
            detail: dict[str, Any] | None = detail_cache.get(source_id) if detail_cache is not None else None
            detail_error: str | None = None
            detail_fetched = detail is not None
            if detail is None and fetch_details and (news.get("articleId") or news.get("id")):
                try:
                    detail = fetch_panews_article_detail(
                        source_id,
                        session=session,
                        timeout_seconds=timeout_seconds,
                    )
                    detail_fetched = True
                    if detail_cache is not None:
                        detail_cache[source_id] = detail
                except requests.HTTPError as exc:
                    status_code = exc.response.status_code if exc.response is not None else None
                    detail_error = str(exc)
                    if detail_cache is not None and status_code in {404, 410}:
                        detail_cache[source_id] = {}
                    print(f"[odaily] panews detail fetch failed id={source_id} error={exc}")
                except Exception as exc:
                    detail_error = str(exc)
                    print(f"[odaily] panews detail fetch failed id={source_id} error={exc}")
            merged_payload = dict(news)
            if isinstance(detail, dict) and detail:
                for key in ("originalLink", "content", "desc", "tags", "series", "aiSummaries"):
                    if key in detail and detail[key] is not None:
                        merged_payload[key] = detail[key]
            raw_content = str(
                merged_payload.get("content")
                or merged_payload.get("desc")
                or merged_payload.get("summary")
                or raw_title
            )
            content = normalize_item_content(raw_title, raw_content, preserve_paragraph_breaks=True)
            source_url = extract_panews_original_link(merged_payload)
            metadata: dict[str, Any] = {"panews_detail_fetched": detail_fetched}
            if detail_error:
                metadata["panews_detail_error"] = detail_error[:300]
            items.append(
                NewsflashItem(
                    "panews",
                    source_id,
                    scrub_competitor_brands(raw_title),
                    content,
                    source_url,
                    str(news.get("publishedAt") or ""),
                    merged_payload,
                    metadata=metadata,
                    exclusion_title=raw_title,
                    exclusion_content=raw_content,
                )
            )
        return items


def fetch_jinse(*, timeout_seconds: float) -> list[NewsflashItem]:
    response = requests.get(
        "https://api.coinmeta.info/live/list",
        params={"limit": 50},
        headers=HEADERS,
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    payload = response.json()
    items: list[NewsflashItem] = []
    for news in _extract_jinse_lives(payload):
        if not isinstance(news, dict):
            continue
        raw_title = str(news.get("title") or extract_jinse_title(news.get("content")) or "").strip()
        if not raw_title:
            continue
        published_at = news.get("created_at") or news.get("published_at") or ""
        live_id = news.get("id")
        source_url = extract_jinse_original_link(news)
        raw_link_for_id = str(news.get("jump_url") or news.get("link") or "")
        source_id = str(news.get("id") or extract_jinse_live_id(raw_link_for_id) or stable_id("jinse", raw_title, str(published_at)))
        raw_content = str(news.get("content") or news.get("summary") or raw_title)
        content = normalize_item_content(raw_title, raw_content)
        items.append(NewsflashItem("jinse", source_id, scrub_competitor_brands(raw_title), content, source_url, str(published_at), news, exclusion_title=raw_title, exclusion_content=raw_content))
    return items


def _extract_jinse_lives(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    lives: list[dict[str, Any]] = []
    for group in payload.get("list") or []:
        if isinstance(group, dict):
            lives.extend(item for item in group.get("lives") or [] if isinstance(item, dict))
    if lives:
        return lives
    data = payload.get("data")
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def extract_jinse_title(content: Any) -> str:
    text = clean_text(strip_html(str(content or "")))
    match = re.match(r"^【([^】]+)】", text)
    return match.group(1).strip() if match else ""


def extract_jinse_original_link(news: dict[str, Any]) -> str | None:
    for key in ("link", "jump_url"):
        value = str(news.get(key) or "").strip()
        if not value:
            continue
        parsed = urlparse(value)
        host = (parsed.netloc or "").lower()
        if host and "jinse" not in host:
            return value
    return None


def extract_jinse_live_id(source_url: str | None) -> str | None:
    if not source_url:
        return None
    match = re.search(r"/lives/(\d+)(?:\.html)?(?:[?#].*)?$", str(source_url))
    return match.group(1) if match else None


def fetch_odaily(*, timeout_seconds: float) -> list[NewsflashItem]:
    payload = _fetch_odaily_payload(timeout_seconds=timeout_seconds)
    items: list[NewsflashItem] = []
    for news in _extract_list(payload):
        raw_title = str(news.get("title") or "").strip()
        if not raw_title:
            continue
        source_id = str(news.get("id") or news.get("newsflashId") or stable_id("odaily", raw_title))
        raw_content = str(news.get("content") or news.get("description") or news.get("summary") or raw_title)
        content = normalize_odaily_content(
            raw_title,
            raw_content,
            preserve_paragraph_breaks=True,
        )
        published_at = str(news.get("publishDate") or news.get("publishedAt") or news.get("createdAt") or news.get("createTime") or "")
        source_url = str(news.get("sourceUrl") or news.get("link") or news.get("url") or f"https://www.odaily.news/zh-CN/newsflash/{source_id}")
        items.append(NewsflashItem("odaily", source_id, clean_text(raw_title), content, source_url, published_at, news, exclusion_title=raw_title, exclusion_content=raw_content))
    return items


def _fetch_odaily_payload(*, timeout_seconds: float) -> Any:
    last_error: Exception | None = None
    for base_url in ("https://api.odaily.news", "https://rss.odaily.news"):
        try:
            response = requests.get(
                f"{base_url}/api/v1/newsflash",
                params={"page": 1, "size": 50, "lang": "zh-cn"},
                headers=HEADERS,
                timeout=timeout_seconds,
            )
            response.raise_for_status()
            return response.json()
        except Exception as exc:
            last_error = exc
    raise RuntimeError(str(last_error) if last_error else "Odaily newsflash request failed")


def _extract_list(payload: Any) -> list[dict[str, Any]]:
    data = payload.get("data", payload) if isinstance(payload, dict) else payload
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for key in ("list", "data", "items", "records", "rows"):
            value = data.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def remove_odaily_prefix(text: str, *, preserve_paragraph_breaks: bool = False) -> str:
    return re.sub(
        r"^Odaily\s*星球日报讯\s*",
        "",
        clean_text(strip_html(text, preserve_paragraph_breaks=preserve_paragraph_breaks), preserve_paragraph_breaks=preserve_paragraph_breaks),
        flags=re.IGNORECASE,
    ).strip()
