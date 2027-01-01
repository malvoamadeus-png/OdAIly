from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable

from packages.common.fxtwitter_fallback import (
    RETRYABLE_FXTWITTER_HTTP_STATUSES,
    XAnonymousUserLookup,
    XUserIdCache,
    XUserLookupResult,
    default_x_user_id_cache_path,
    extract_http_status,
    filter_with_replies_results,
    recover_fxtwitter_timeline,
)


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


FXTWITTER_BASE_URL = "https://api.fxtwitter.com"
DEFAULT_OUTPUT_ROOT = Path("data/runtime/hottopic")
X_ARTICLE_URL_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:x|twitter)\.com/i/article/\d+", re.IGNORECASE)
X_ARTICLE_CONTEXT_KEYS = {"quote", "quoted_tweet", "quote_tweet", "quoted_status", "replying_to_status"}
X_ARTICLE_CACHE_CAPACITY = 512
_x_article_cache: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
_x_article_cache_lock = threading.Lock()
_user_id_cache_lock = threading.Lock()
_default_user_id_cache: XUserIdCache | None = None
_default_user_lookup: XAnonymousUserLookup | None = None


def _get_user_id_cache() -> XUserIdCache:
    global _default_user_id_cache
    with _user_id_cache_lock:
        if _default_user_id_cache is None:
            _default_user_id_cache = XUserIdCache(cache_path=default_x_user_id_cache_path("hottopic"))
        return _default_user_id_cache


def _get_user_lookup() -> XAnonymousUserLookup:
    global _default_user_lookup
    with _user_id_cache_lock:
        if _default_user_lookup is None:
            _default_user_lookup = XAnonymousUserLookup()
        return _default_user_lookup


def resolve_x_user(screen_name: str) -> XUserLookupResult:
    return _get_user_lookup().lookup(screen_name)


def flush_user_id_cache() -> None:
    cache: XUserIdCache | None
    with _user_id_cache_lock:
        cache = _default_user_id_cache
    if cache is not None:
        cache.flush()


def close_capture_helpers() -> None:
    global _default_user_lookup
    with _user_id_cache_lock:
        cache = _default_user_id_cache
        lookup = _default_user_lookup
        _default_user_lookup = None
    if cache is not None:
        cache.flush()
    if lookup is not None:
        lookup.close()


@dataclass
class AccountRow:
    screen_name: str
    name: str
    description: str
    followers_count: int
    statuses_count: int
    protected: bool
    url: str


@dataclass
class ContentItem:
    account_screen_name: str
    account_name: str
    tweet_id: str
    activity_type: str
    author_screen_name: str
    author_name: str
    created_at: str
    created_at_iso: str
    url: str
    text: str
    expanded_text: str
    quote_id: str | None
    quote_author_screen_name: str | None
    quote_text: str | None
    reply_to: str | None
    replies: int
    reposts: int
    quotes: int
    likes: int
    views: int
    investment_materials: list[dict[str, Any]] = field(default_factory=list)
    investment_only: bool = False


def int_value(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def bool_value(value: Any) -> bool:
    return str(value or "").strip().lower() in {"true", "1", "yes"}


def compact_text(value: Any) -> str:
    if isinstance(value, str):
        return " ".join(value.split())
    return ""


def nested_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def author_username(payload: dict[str, Any]) -> str:
    return str(nested_dict(payload.get("author")).get("screen_name") or "").strip().lstrip("@")


def author_name(payload: dict[str, Any]) -> str:
    author = nested_dict(payload.get("author"))
    return str(author.get("name") or "").strip() or author_username(payload)


def find_quote(payload: dict[str, Any]) -> dict[str, Any] | None:
    for key in ("quote", "quoted_tweet", "quote_tweet", "quoted_status"):
        value = payload.get(key)
        if isinstance(value, dict) and value:
            return value
    return None


def _article_text(article: dict[str, Any]) -> str:
    content = article.get("content")
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except (TypeError, ValueError):
            content = None
    blocks = nested_dict(content).get("blocks")
    lines: list[str] = []
    if isinstance(blocks, list):
        for block in blocks:
            if not isinstance(block, dict):
                continue
            value = block.get("text")
            text = compact_text(value.get("text") if isinstance(value, dict) else value)
            if not text:
                continue
            block_type = str(block.get("type") or "unstyled")
            prefix = {
                "header-one": "# ",
                "header-two": "## ",
                "header-three": "### ",
                "blockquote": "> ",
                "unordered-list-item": "- ",
                "ordered-list-item": "1. ",
            }.get(block_type, "")
            lines.append(f"{prefix}{text}")
    if lines:
        return "\n".join(lines)
    return compact_text(article.get("body") or article.get("text") or article.get("preview_text"))


def _find_x_articles(payload: dict[str, Any]) -> list[dict[str, Any]]:
    articles: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            article = value.get("article")
            if isinstance(article, dict):
                identity = (
                    str(article.get("id") or ""),
                    compact_text(article.get("title")),
                    _article_text(article),
                )
                if identity not in seen and any(identity):
                    seen.add(identity)
                    articles.append(article)
            for key, nested in value.items():
                if key not in X_ARTICLE_CONTEXT_KEYS:
                    visit(nested)
        elif isinstance(value, list):
            for nested in value:
                visit(nested)

    visit(payload)
    return articles


def _has_x_article_link(payload: dict[str, Any]) -> bool:
    values = [payload.get("text"), payload.get("raw_text")]
    entities = nested_dict(payload.get("entities"))
    urls = entities.get("urls")
    if isinstance(urls, list):
        for value in urls:
            if isinstance(value, dict):
                values.extend((value.get("expanded_url"), value.get("url")))
    return any(X_ARTICLE_URL_RE.search(str(value or "")) for value in values)


def _fetch_x_articles(
    account: AccountRow,
    item: dict[str, Any],
    *,
    cutoff: datetime,
    retries: int,
    before_request: Callable[[], None] | None,
) -> dict[str, Any]:
    author = author_username(item)
    created = parse_created_at(str(item.get("created_at") or ""))
    if (author and author.lower() != account.screen_name.lower()) or created is None or created < cutoff:
        return item
    articles = _find_x_articles(item)
    tweet_id = str(item.get("id") or "").strip()
    if not articles and tweet_id:
        with _x_article_cache_lock:
            cached_articles = _x_article_cache.get(tweet_id)
            if cached_articles is not None:
                _x_article_cache.move_to_end(tweet_id)
                articles = cached_articles
    if not articles and _has_x_article_link(item):
        if not tweet_id:
            raise ValueError("X Article link found without a post id")
        last_error: Exception | None = None
        for attempt in range(max(0, retries) + 1):
            try:
                if before_request is not None:
                    before_request()
                payload = fetch_json(f"{FXTWITTER_BASE_URL}/{account.screen_name}/status/{tweet_id}")
                detail = nested_dict(payload.get("tweet")) or payload
                articles = _find_x_articles(detail)
                if not articles:
                    raise ValueError(f"FXTwitter Article detail missing for post {tweet_id}")
                break
            except Exception as exc:
                last_error = exc
                if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
                    break
                if attempt >= max(0, retries) or not _should_retry_request(exc):
                    break
                time.sleep(0.8 * (attempt + 1))
        if not articles:
            if last_error is not None:
                raise last_error
            raise ValueError(f"FXTwitter Article detail missing for post {tweet_id}")
    if not articles:
        return item
    if tweet_id:
        with _x_article_cache_lock:
            _x_article_cache[tweet_id] = articles
            _x_article_cache.move_to_end(tweet_id)
            while len(_x_article_cache) > X_ARTICLE_CACHE_CAPACITY:
                _x_article_cache.popitem(last=False)
    enriched = dict(item)
    enriched["_hottopic_x_articles"] = articles
    return enriched


def _format_x_articles(articles: list[dict[str, Any]]) -> list[str]:
    sections: list[str] = []
    for article in articles:
        title = compact_text(article.get("title"))
        body = _article_text(article)
        if not title and not body:
            continue
        lines = ["【X文章】"]
        if title:
            lines.append(f"标题：{title}")
        if body:
            lines.append(f"正文：{body}")
        sections.append("\n".join(lines))
    return sections


def parse_created_at(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip()
    for fmt in ("%a %b %d %H:%M:%S %z %Y", "%Y-%m-%d %H:%M:%S %z"):
        try:
            return datetime.strptime(raw, fmt).astimezone(UTC)
        except ValueError:
            continue
    return None


def load_accounts(path: Path) -> list[AccountRow]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    accounts: list[AccountRow] = []
    seen: set[str] = set()
    for row in rows:
        screen_name = str(row.get("screen_name") or row.get("username") or "").strip().lstrip("@")
        if not screen_name or screen_name.lower() in seen:
            continue
        seen.add(screen_name.lower())
        accounts.append(
            AccountRow(
                screen_name=screen_name,
                name=str(row.get("name") or "").strip(),
                description=str(row.get("description") or "").strip(),
                followers_count=int_value(row.get("followers_count")),
                statuses_count=int_value(row.get("statuses_count") or row.get("tweet_count")),
                protected=bool_value(row.get("protected")),
                url=str(row.get("url") or f"https://twitter.com/{screen_name}").strip(),
            )
        )
    return accounts


def fetch_json(url: str, params: dict[str, Any] | None = None, *, timeout: float = 25.0) -> dict[str, Any]:
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "hottopic-recent-activity-filter/0.1",
            "Accept": "application/json,text/plain,*/*",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return payload if isinstance(payload, dict) else {}


def is_pure_repost(account: str, item: dict[str, Any]) -> bool:
    reposted_by = nested_dict(item.get("reposted_by"))
    reposted_by_username = str(reposted_by.get("screen_name") or "").strip().lstrip("@")
    original_author = author_username(item)
    return bool(
        reposted_by_username
        and reposted_by_username.lower() == account.lower()
        and original_author
        and original_author.lower() != account.lower()
    )


def reply_target(item: dict[str, Any]) -> str | None:
    replying_to = item.get("replying_to")
    if isinstance(replying_to, dict):
        target = str(replying_to.get("status") or replying_to.get("id") or replying_to.get("screen_name") or "").strip()
        if target:
            return target
    if isinstance(replying_to, str) and replying_to.strip():
        return replying_to.strip()
    if isinstance(replying_to, list) and replying_to:
        return ",".join(str(value).strip() for value in replying_to if str(value).strip()) or None
    status = nested_dict(item.get("replying_to_status"))
    status_id = str(status.get("id") or "").strip()
    return status_id or None


def _material_record(
    raw: dict[str, Any],
    *,
    role: str,
    relation: str,
    activity_at: datetime | None = None,
    activity_time_complete: bool = True,
) -> dict[str, Any] | None:
    material_id = str(raw.get("id") or raw.get("rest_id") or "").strip()
    text = compact_text(raw.get("text") or raw.get("raw_text"))
    author = author_username(raw)
    created_at = str(raw.get("created_at") or "").strip()
    created = parse_created_at(created_at)
    if not material_id:
        return None
    entities = nested_dict(raw.get("entities"))
    urls = entities.get("urls") if isinstance(entities.get("urls"), list) else []
    links = [
        str(value.get("expanded_url") or value.get("url") or "").strip()
        for value in urls[:10]
        if isinstance(value, dict) and (value.get("expanded_url") or value.get("url"))
    ]
    attachments = raw.get("media") or nested_dict(raw.get("extended_entities")).get("media") or []
    attachment_info = []
    if isinstance(attachments, list):
        for value in attachments[:8]:
            if not isinstance(value, dict):
                continue
            attachment_info.append({
                "type": str(value.get("type") or value.get("media_type") or ""),
                "url": str(value.get("url") or value.get("media_url_https") or ""),
                "expanded_url": str(value.get("expanded_url") or ""),
                "alt_text": str(value.get("alt_text") or ""),
            })
    if not text and not links and not attachment_info:
        return None
    canonical_created = created.isoformat() if created else None
    selected_activity = activity_at or created
    return {
        "material_id": material_id,
        "author_screen_name": author,
        "author_name": author_name(raw),
        "created_at": created_at,
        "created_at_iso": canonical_created,
        "activity_at": selected_activity.isoformat() if selected_activity else None,
        "activity_time_complete": bool(activity_time_complete and selected_activity),
        "url": str(raw.get("url") or (f"https://x.com/{author}/status/{material_id}" if author else "")),
        "text": text,
        "role": role,
        "relation": relation,
        "links": links,
        "attachments": attachment_info,
    }


def investment_materials_from_item(account: AccountRow, item: dict[str, Any]) -> list[dict[str, Any]]:
    repost = is_pure_repost(account.screen_name, item)
    activity_at = None
    for key in ("reposted_at", "retweeted_at", "repost_created_at", "activity_created_at"):
        activity_at = parse_created_at(str(item.get(key) or ""))
        if activity_at:
            break
    if activity_at is None:
        repost_payload = nested_dict(item.get("repost")) or nested_dict(item.get("retweeted_status"))
        activity_at = parse_created_at(str(repost_payload.get("created_at") or ""))

    root = _material_record(
        item,
        role="source_post",
        relation="repost" if repost else "reply" if reply_target(item) else "quote" if find_quote(item) else "original",
        activity_at=activity_at if repost else None,
        activity_time_complete=not repost or activity_at is not None,
    )
    materials = [root] if root else []
    quote = find_quote(item)
    if quote:
        quoted = _material_record(quote, role="quoted_post", relation="quoted_by")
        if quoted:
            materials.append(quoted)
    parent = nested_dict(item.get("replying_to_status")) or nested_dict(item.get("in_reply_to_status"))
    if parent:
        reply_parent = _material_record(parent, role="reply_parent", relation="replied_to")
        if reply_parent:
            materials.append(reply_parent)
    return materials


def item_to_content(
    account: AccountRow,
    item: dict[str, Any],
    *,
    cutoff: datetime,
    include_investment_materials: bool = False,
) -> ContentItem | None:
    pure_repost = is_pure_repost(account.screen_name, item)
    investment_materials = investment_materials_from_item(account, item) if include_investment_materials else []
    created = parse_created_at(str(item.get("created_at") or ""))
    activity_created = next(
        (parse_created_at(str(material.get("activity_at") or "")) for material in investment_materials
         if material.get("relation") == "repost" and material.get("activity_at")),
        None,
    )
    eligibility_time = activity_created if pure_repost and activity_created else created
    if eligibility_time is None:
        return None
    outside_collection_window = eligibility_time < cutoff
    if outside_collection_window and not include_investment_materials:
        return None
    if outside_collection_window and not investment_materials:
        return None

    tweet_id = str(item.get("id") or "").strip()
    text = compact_text(item.get("text") or item.get("raw_text"))
    quote = find_quote(item)
    quote_id = None
    quote_author = None
    quote_text = None
    expanded_parts: list[str] = []
    if text:
        expanded_parts.append(text)
    if quote:
        quote_id = str(quote.get("id") or "").strip() or None
        quote_author = author_username(quote) or None
        quote_text = compact_text(quote.get("text") or quote.get("raw_text")) or None
        if quote_text:
            expanded_parts.append(f"引用 @{quote_author or 'unknown'}: {quote_text}")
    article_values = item.get("_hottopic_x_articles")
    if isinstance(article_values, list):
        expanded_parts.extend(
            _format_x_articles([article for article in article_values if isinstance(article, dict)])
        )
    expanded_text = "\n".join(expanded_parts).strip()
    investment_only = bool(include_investment_materials and (outside_collection_window or pure_repost or not expanded_text))
    if outside_collection_window:
        text = ""
        expanded_text = ""
    if not tweet_id or (not expanded_text and not investment_only):
        return None

    if pure_repost and investment_only:
        activity_type = "repost"
        expanded_text = ""
        text = ""

    reply_to = reply_target(item)
    activity_type = "repost" if pure_repost else "quote" if quote else "reply" if reply_to else "original"
    return ContentItem(
        account_screen_name=account.screen_name,
        account_name=account.name,
        tweet_id=tweet_id,
        activity_type=activity_type,
        author_screen_name=author_username(item),
        author_name=author_name(item),
        created_at=str(item.get("created_at") or "").strip(),
        created_at_iso=eligibility_time.isoformat(),
        url=str(item.get("url") or f"https://x.com/{author_username(item)}/status/{tweet_id}"),
        text=text,
        expanded_text=expanded_text,
        quote_id=quote_id,
        quote_author_screen_name=quote_author,
        quote_text=quote_text,
        reply_to=reply_to,
        replies=int_value(item.get("replies")),
        reposts=int_value(item.get("reposts") or item.get("retweets")),
        quotes=int_value(item.get("quotes")),
        likes=int_value(item.get("likes")),
        views=int_value(item.get("views")),
        investment_materials=investment_materials,
        investment_only=investment_only,
    )


def latest_post_snapshot(account: AccountRow, results: list[dict[str, Any]]) -> dict[str, Any] | None:
    candidates: list[tuple[datetime, dict[str, Any]]] = []
    for raw in results:
        created = parse_created_at(str(raw.get("created_at") or ""))
        if created is not None:
            candidates.append((created, raw))
    if not candidates:
        return None
    created, raw = max(candidates, key=lambda pair: pair[0])
    tweet_id = str(raw.get("id") or "").strip()
    author = author_username(raw) or account.screen_name
    return {
        "latest_post_id": tweet_id,
        "latest_post_created_at": str(raw.get("created_at") or "").strip(),
        "latest_post_created_at_iso": created.isoformat(),
        "latest_post_url": str(raw.get("url") or f"https://x.com/{author}/status/{tweet_id}"),
        "latest_post_activity_type": "repost" if is_pure_repost(account.screen_name, raw) else "post",
        "latest_post_text": compact_text(raw.get("text") or raw.get("raw_text")),
    }


def _should_retry_request(error: Exception) -> bool:
    status = extract_http_status(error)
    if status is None:
        return True
    return status in {408, 425} or status >= 500


def _fetch_profile_statuses_with_fallback(
    screen_name: str,
    *,
    count: int,
    retries: int,
    before_request: Callable[[], None] | None,
    include_reposts: bool,
    user_id_cache: XUserIdCache | None = None,
    user_resolver: Callable[[str], XUserLookupResult] | None = None,
) -> tuple[list[dict[str, Any]] | None, list[dict[str, Any]] | None, dict[str, Any] | None]:
    cache = user_id_cache or _get_user_id_cache()
    resolver = user_resolver or resolve_x_user
    primary_url = f"{FXTWITTER_BASE_URL}/2/profile/{screen_name}/statuses"
    params = {"count": max(1, min(count, 100))}

    last_error: Exception | None = None
    primary_attempts = max(0, retries) + 1
    if os.getenv("HOTTOPIC_FXTWITTER_TIMELINE_MODE", "").strip().lower() == "with_replies":
        primary_attempts = 0
        last_error = urllib.error.HTTPError(primary_url, 503, "FXTwitter default route bypassed", None, None)
        if not cache.get(screen_name):
            try:
                if before_request is not None:
                    before_request()
                payload = fetch_json(primary_url, {**params, "with_replies": 1})
                results = payload.get("results")
                if payload.get("code", 200) == 200 and isinstance(results, list):
                    raw = [item for item in results if isinstance(item, dict)]
                    cache.learn_from_fxtwitter_results(screen_name, raw)
                    return filter_with_replies_results(raw, screen_name=screen_name, include_reposts=include_reposts), raw, None
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code == 429:
                    return None, None, {
                        "kind": "rate_limited", "error": str(exc), "http_status": 429,
                        "retryable": False, "retry_after_seconds": retry_after_seconds(exc),
                    }
            except (OSError, ValueError):
                pass
    for attempt in range(primary_attempts):
        try:
            if before_request is not None:
                before_request()
            payload = fetch_json(primary_url, params)
            payload_code = payload.get("code")
            results = payload.get("results")
            if isinstance(results, list) and not (
                isinstance(payload_code, int)
                and payload_code in RETRYABLE_FXTWITTER_HTTP_STATUSES
                and not results
            ):
                raw_results = [raw for raw in results if isinstance(raw, dict)]
                cache.learn_from_fxtwitter_results(screen_name, raw_results)
                return raw_results, raw_results, None
            if isinstance(payload_code, int) and payload_code in RETRYABLE_FXTWITTER_HTTP_STATUSES:
                raise urllib.error.HTTPError(
                    primary_url,
                    payload_code,
                    f"FXTwitter returned code {payload_code}",
                    None,
                    None,
                )
            return None, None, {"kind": "parse_empty", "error": "missing results", "retryable": False}
        except Exception as exc:
            last_error = exc
            http_status = extract_http_status(exc)
            if http_status == 429:
                info: dict[str, Any] = {
                    "kind": "rate_limited",
                    "error": str(exc),
                    "http_status": 429,
                    "retryable": False,
                }
                retry_after = retry_after_seconds(exc) if isinstance(exc, urllib.error.HTTPError) else 0.0
                if retry_after > 0:
                    info["retry_after_seconds"] = retry_after
                return None, None, info
            if not _should_retry_request(exc):
                break
            if attempt < retries:
                time.sleep(0.8 * (attempt + 1))

    if last_error is None:
        return None, None, {"kind": "fetch_failed", "error": "FXTwitter returned no response", "retryable": False}

    http_status = extract_http_status(last_error)
    if http_status in RETRYABLE_FXTWITTER_HTTP_STATUSES:
        fallback = recover_fxtwitter_timeline(
            screen_name=screen_name,
            count=count,
            primary_url=primary_url,
            primary_error=last_error,
            primary_status=http_status,
            fetch_url=fetch_json,
            user_id_cache=cache,
            resolve_user=resolver,
            include_reposts=include_reposts,
            base_url=FXTWITTER_BASE_URL,
            before_fallback_request=before_request,
        )
        if fallback.ok:
            return fallback.results, fallback.raw_results, None
        if fallback.confirmed_not_found:
            return None, None, {
                "kind": "not_found",
                "error": fallback.error_message or str(last_error),
                "http_status": 404,
                "retryable": False,
            }
        if fallback.http_status == 429:
            fb_err = fallback.error
            info = {
                "kind": "rate_limited",
                "error": fallback.error_message or str(fb_err or last_error),
                "http_status": 429,
                "retryable": False,
            }
            retry_after = retry_after_seconds(fb_err) if isinstance(fb_err, urllib.error.HTTPError) else 0.0
            if retry_after > 0:
                info["retry_after_seconds"] = retry_after
            return None, None, info

        effective_status = fallback.http_status
        effective_error = fallback.error or last_error
        is_retryable = (
            effective_status in {408, 425}
            or (effective_status is not None and effective_status >= 500)
            or (effective_status is None and _should_retry_request(effective_error))
        )
        info = {
            "kind": "fetch_failed",
            "error": fallback.error_message or str(effective_error),
            "retryable": is_retryable,
        }
        if effective_status is not None:
            info["http_status"] = effective_status
        return None, None, info

    info = {
        "kind": "fetch_failed",
        "error": str(last_error),
        "retryable": _should_retry_request(last_error),
    }
    if http_status is not None:
        info["http_status"] = http_status
    return None, None, info


def fetch_account_identity_snapshot(
    screen_name: str,
    *,
    post_count: int = 4,
    timeline_count: int = 20,
    retries: int = 1,
    before_request: Callable[[], None] | None = None,
    user_id_cache: XUserIdCache | None = None,
    user_resolver: Callable[[str], XUserLookupResult] | None = None,
) -> dict[str, Any]:
    """Read a candidate's public profile fields and latest original posts."""
    normalized = screen_name.strip().lstrip("@")
    if not normalized:
        return {"status": "failed", "error": "empty account handle"}
    results, raw_results, fetch_error = _fetch_profile_statuses_with_fallback(
        normalized,
        count=timeline_count,
        retries=retries,
        before_request=before_request,
        include_reposts=False,
        user_id_cache=user_id_cache,
        user_resolver=user_resolver,
    )
    if results is None:
        assert fetch_error is not None
        if fetch_error.get("kind") == "parse_empty":
            return {"status": "failed", "error": "FXTwitter profile response had no results list"}
        return {"status": "failed", "error": str(fetch_error.get("error") or "FXTwitter returned no response")}

    target = normalized.lower()
    own_posts: list[tuple[datetime, dict[str, Any]]] = []
    profile: dict[str, Any] | None = None
    for raw in raw_results or results:
        if not isinstance(raw, dict):
            continue
        author = nested_dict(raw.get("author"))
        author_handle = str(author.get("screen_name") or "").strip().lstrip("@")
        if author_handle.lower() == target and profile is None:
            profile = author
            break
    for raw in results:
        if not isinstance(raw, dict):
            continue
        author = nested_dict(raw.get("author"))
        author_handle = str(author.get("screen_name") or "").strip().lstrip("@")
        if author_handle.lower() == target and profile is None:
            profile = author
        if author_handle.lower() != target or is_pure_repost(normalized, raw):
            continue
        created = parse_created_at(str(raw.get("created_at") or ""))
        text = compact_text(raw.get("text") or raw.get("raw_text"))
        if created is None or not text:
            continue
        own_posts.append((created, raw))

    if profile is None:
        return {"status": "failed", "error": "FXTwitter timeline did not include the requested account profile"}

    posts: list[dict[str, str]] = []
    for created, raw in sorted(own_posts, key=lambda item: item[0], reverse=True)[: max(1, min(post_count, 4))]:
        tweet_id = str(raw.get("id") or "").strip()
        posts.append(
            {
                "tweet_id": tweet_id,
                "created_at": created.isoformat(),
                "url": str(raw.get("url") or f"https://x.com/{normalized}/status/{tweet_id}"),
                "text": compact_text(raw.get("text") or raw.get("raw_text"))[:2000],
            }
        )
    return {
        "status": "succeeded",
        "profile": {
            "handle": normalized,
            "display_name": str(profile.get("name") or "").strip(),
            "bio": str(profile.get("description") or profile.get("raw_description") or "").strip()[:2000],
            "profile_url": str(profile.get("url") or f"https://x.com/{normalized}"),
            "posts": posts,
        },
    }


def retry_after_seconds(error: urllib.error.HTTPError, *, now: datetime | None = None) -> float:
    """Parse either permitted Retry-After form into a non-negative delay."""
    raw = error.headers.get("Retry-After") if error.headers is not None else None
    if raw is None:
        return 0.0
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    try:
        retry_at = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        return 0.0
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=UTC)
    reference = now or datetime.now(UTC)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    return max(0.0, (retry_at.astimezone(UTC) - reference.astimezone(UTC)).total_seconds())


def scan_account(
    account: AccountRow,
    *,
    cutoff: datetime,
    timeline_count: int,
    retries: int,
    before_request: Callable[[], None] | None = None,
    include_investment_materials: bool = False,
    include_x_articles: bool = False,
    user_id_cache: XUserIdCache | None = None,
    user_resolver: Callable[[str], XUserLookupResult] | None = None,
) -> tuple[list[ContentItem], dict[str, Any] | None, dict[str, Any] | None]:
    if account.protected:
        return [], None, {"account": account.screen_name, "kind": "protected", "error": "protected account skipped"}
    raw_results, _full_results, fetch_error = _fetch_profile_statuses_with_fallback(
        account.screen_name,
        count=timeline_count,
        retries=retries,
        before_request=before_request,
        include_reposts=True,
        user_id_cache=user_id_cache,
        user_resolver=user_resolver,
    )
    if raw_results is None:
        assert fetch_error is not None
        if fetch_error.get("kind") == "parse_empty":
            return [], None, {"account": account.screen_name, "kind": "parse_empty", "error": "missing results"}
        error: dict[str, Any] = {
            "account": account.screen_name,
            "kind": str(fetch_error.get("kind") or "fetch_failed"),
            "error": str(fetch_error.get("error") or "fetch_failed"),
        }
        if fetch_error.get("http_status") is not None:
            error["http_status"] = fetch_error["http_status"]
        if fetch_error.get("retryable"):
            error["retryable"] = True
        if fetch_error.get("retry_after_seconds"):
            error["retry_after_seconds"] = fetch_error["retry_after_seconds"]
        return [], None, error

    latest = latest_post_snapshot(account, raw_results)
    article_errors: list[tuple[str, Exception]] = []
    if include_x_articles:
        enriched_results: list[dict[str, Any]] = []
        for raw in raw_results:
            try:
                enriched_results.append(
                    _fetch_x_articles(
                        account,
                        raw,
                        cutoff=cutoff,
                        retries=retries,
                        before_request=before_request,
                    )
                )
            except Exception as exc:
                article_errors.append((str(raw.get("id") or "unknown"), exc))
        raw_results = enriched_results
    items = [
        content
        for raw in raw_results
        for content in [item_to_content(account, raw, cutoff=cutoff, include_investment_materials=include_investment_materials)]
        if content is not None
    ]
    if not include_x_articles or not article_errors:
        return items, latest, None
    http_errors = [error for _tweet_id, error in article_errors if isinstance(error, urllib.error.HTTPError)]
    rate_limit_error = next((error for error in http_errors if error.code == 429), None)
    error = {
        "account": account.screen_name,
        "kind": "rate_limited" if rate_limit_error else "article_fetch_failed",
        "error": "; ".join(
            f"{tweet_id}: {type(exc).__name__}: {exc}" for tweet_id, exc in article_errors
        ),
    }
    reported_http_error = rate_limit_error or (http_errors[0] if http_errors else None)
    if reported_http_error:
        error["http_status"] = reported_http_error.code
    if rate_limit_error is not None:
        retry_after = retry_after_seconds(rate_limit_error)
        if retry_after > 0:
            error["retry_after_seconds"] = retry_after
    elif any(_should_retry_request(exc) for _tweet_id, exc in article_errors):
        error["retryable"] = True
    return items, latest, error


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def find_default_csv() -> Path:
    matches = sorted(Path.cwd().glob("twitter-*.csv"))
    if not matches:
        raise FileNotFoundError("No twitter-*.csv file found in current workspace")
    return matches[0]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Filter followed X accounts with activity in the last N hours.")
    parser.add_argument("--csv", default="", help="Path to following CSV. Defaults to twitter-*.csv in cwd.")
    parser.add_argument("--hours", type=int, default=48)
    parser.add_argument("--timeline-count", type=int, default=50)
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--retries", type=int, default=1)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--stale-days", type=int, default=90)
    parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    input_path = Path(args.csv) if args.csv else find_default_csv()
    accounts = load_accounts(input_path)
    if args.limit:
        accounts = accounts[: args.limit]

    now = datetime.now(UTC)
    cutoff = now - timedelta(hours=args.hours)
    run_id = now.strftime("%Y%m%dT%H%M%SZ")
    output_dir = Path(args.output_root) / run_id

    all_items: list[ContentItem] = []
    errors: list[dict[str, Any]] = []
    latest_posts: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as executor:
        futures = {
            executor.submit(
                scan_account,
                account,
                cutoff=cutoff,
                timeline_count=args.timeline_count,
                retries=args.retries,
            ): account
            for account in accounts
        }
        for index, future in enumerate(as_completed(futures), 1):
            account = futures[future]
            try:
                items, latest, error = future.result()
            except Exception as exc:
                items, latest, error = [], None, {"account": account.screen_name, "kind": "unexpected", "error": str(exc)}
            all_items.extend(items)
            if latest:
                latest_posts[account.screen_name] = latest
            if error:
                errors.append(error)
            if index % 50 == 0:
                print(f"scanned={index}/{len(accounts)} active_accounts={len({item.account_screen_name for item in all_items})}", file=sys.stderr)

    all_items.sort(key=lambda item: item.created_at_iso, reverse=True)
    items_by_account: dict[str, list[ContentItem]] = {}
    for item in all_items:
        items_by_account.setdefault(item.account_screen_name, []).append(item)

    account_lookup = {account.screen_name: account for account in accounts}
    stale_cutoff = now - timedelta(days=args.stale_days)
    account_activity: list[dict[str, Any]] = []
    for account in accounts:
        latest = latest_posts.get(account.screen_name, {})
        latest_iso = str(latest.get("latest_post_created_at_iso") or "")
        account_activity.append(
            {
                "screen_name": account.screen_name,
                "name": account.name,
                "followers_count": account.followers_count,
                "url": account.url,
                **latest,
                "active_in_window": account.screen_name in items_by_account,
                "stale_90d": bool(latest_iso and datetime.fromisoformat(latest_iso) < stale_cutoff),
                "scan_status": "ok" if account.screen_name in latest_posts else "error_or_protected",
            }
        )
    stale_accounts = [row for row in account_activity if row["stale_90d"]]
    active_accounts = []
    for screen_name, items in sorted(items_by_account.items(), key=lambda pair: (len(pair[1]), pair[1][0].created_at_iso), reverse=True):
        account = account_lookup[screen_name]
        active_accounts.append(
            {
                "screen_name": screen_name,
                "name": account.name,
                "followers_count": account.followers_count,
                "recent_item_count": len(items),
                "latest_created_at": items[0].created_at,
                "latest_created_at_iso": items[0].created_at_iso,
                "original_count": sum(1 for item in items if item.activity_type == "original"),
                "quote_count": sum(1 for item in items if item.activity_type == "quote"),
                "reply_count": sum(1 for item in items if item.activity_type == "reply"),
                "url": account.url,
                **latest_posts.get(screen_name, {}),
            }
        )
    inactive_accounts = [
        {
            "screen_name": account.screen_name,
            "name": account.name,
            "followers_count": account.followers_count,
            "protected": account.protected,
            "url": account.url,
            **latest_posts.get(account.screen_name, {}),
        }
        for account in accounts
        if account.screen_name not in items_by_account
    ]

    summary = {
        "run_id": run_id,
        "input_csv": str(input_path),
        "hours": args.hours,
        "timeline_count": args.timeline_count,
        "workers": args.workers,
        "started_reference_utc": now.isoformat(),
        "cutoff_utc": cutoff.isoformat(),
        "input_account_count": len(accounts),
        "active_account_count": len(active_accounts),
        "inactive_account_count": len(inactive_accounts),
        "content_item_count": len(all_items),
        "error_count": len(errors),
        "stale_days": args.stale_days,
        "stale_account_count": len(stale_accounts),
        "unresolved_account_count": sum(1 for row in account_activity if row["scan_status"] != "ok"),
        "activity_type_counts": {
            "original": sum(1 for item in all_items if item.activity_type == "original"),
            "quote": sum(1 for item in all_items if item.activity_type == "quote"),
            "reply": sum(1 for item in all_items if item.activity_type == "reply"),
        },
        "top_active_accounts": active_accounts[:30],
    }

    write_json(output_dir / "summary.json", summary)
    write_json(output_dir / "content_items.json", [asdict(item) for item in all_items])
    write_json(output_dir / "active_accounts.json", active_accounts)
    write_json(output_dir / "inactive_accounts.json", inactive_accounts)
    write_json(output_dir / "account_activity.json", account_activity)
    write_json(output_dir / "stale_accounts_90d.json", stale_accounts)
    write_json(output_dir / "errors.json", errors)
    write_csv(output_dir / "active_accounts.csv", active_accounts, list(active_accounts[0].keys()) if active_accounts else ["screen_name"])
    content_rows = [asdict(item) for item in all_items]
    write_csv(output_dir / "content_items.csv", content_rows, list(content_rows[0].keys()) if content_rows else ["tweet_id"])
    write_csv(output_dir / "inactive_accounts.csv", inactive_accounts, list(inactive_accounts[0].keys()) if inactive_accounts else ["screen_name"])
    write_csv(output_dir / "account_activity.csv", account_activity, list(account_activity[0].keys()) if account_activity else ["screen_name"])
    write_csv(output_dir / "stale_accounts_90d.csv", stale_accounts, list(stale_accounts[0].keys()) if stale_accounts else ["screen_name"])

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
