from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from packages.common.paths import get_paths

MIN_TEXT_LENGTH = 10
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
ALLOWED_DOCUMENT_EXTENSIONS = frozenset(
    {".doc", ".docx", ".pdf", ".txt", ".md", ".rtf", ".odt", ".wps"}
)
MSX_MUTED_ARTICLE_KEYWORD = "每日观察"
MSX_MUTED_ARTICLE_FORWARD_REASON = "命中 MSX 每日观察屏蔽规则，已静默不转发微信群"

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_AT_MENTION_RE = re.compile(r"@\S+")
_SAFE_FILENAME_RE = re.compile(r"[^\w.\-\u4e00-\u9fff ]+", re.UNICODE)
_MSX_SOURCE_RE = re.compile(r"(?<![A-Za-z0-9])msx(?![A-Za-z0-9])", re.IGNORECASE)
_FOLLOWUP_CUE_RE = re.compile(
    r"(?:老师|麻烦|辛苦|更新|发了|没发|未发|审核|看看|看一下|催|进度|好了|发布|稿件|文章|专栏|"
    r"问下|请问|还没|几时|啥时候|什么时候|推一下|帮忙|搞定|上线了吗|发了吗|看了吗|弄好)"
)


def strip_urls(text: str) -> str:
    return _URL_RE.sub("", text or "")


def strip_at_mentions(text: str) -> str:
    """Remove @mentions while preserving line structure."""
    if not text:
        return ""
    cleaned_lines: list[str] = []
    for line in str(text).splitlines():
        without_at = _AT_MENTION_RE.sub("", line)
        collapsed = re.sub(r"[ \t\u3000]{2,}", " ", without_at).strip()
        if collapsed:
            cleaned_lines.append(collapsed)
    return "\n".join(cleaned_lines).strip()


def compact_text_length(text: str) -> int:
    """Count non-whitespace Unicode chars after stripping URLs and @mentions."""
    cleaned = _AT_MENTION_RE.sub("", _URL_RE.sub("", str(text or "")))
    return sum(1 for char in cleaned if not char.isspace())


def sanitize_filename(name: str, *, fallback: str = "document") -> str:
    raw_name = Path(str(name or "")).name.strip()
    cleaned = _SAFE_FILENAME_RE.sub("_", raw_name).strip(" ._")
    if not cleaned:
        return fallback
    return cleaned[:120]


def extract_document_meta(message: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return validated Telegram document metadata if supported and <= 20 MB."""
    if not isinstance(message, dict):
        return None
    doc = message.get("document")
    if not isinstance(doc, dict):
        return None
    file_id = str(doc.get("file_id") or "").strip()
    if not file_id:
        return None
    raw_name = str(doc.get("file_name") or "").strip()
    safe_name = sanitize_filename(raw_name, fallback="")
    ext = Path(raw_name or safe_name).suffix.lower()
    if not safe_name or ext not in ALLOWED_DOCUMENT_EXTENSIONS:
        return None
    raw_size = doc.get("file_size")
    file_size: int | None = None
    if raw_size is not None:
        try:
            file_size = int(raw_size)
        except (TypeError, ValueError):
            return None
        if file_size < 0 or file_size > MAX_DOCUMENT_BYTES:
            return None
    mime_type = str(doc.get("mime_type") or "").strip() or None
    return {
        "file_id": file_id,
        "file_name": safe_name,
        "mime_type": mime_type,
        "file_size": file_size,
    }


def extract_reply_context(message: dict[str, Any] | None) -> tuple[int | None, str | None]:
    """Extract reply_to_message.message_id and a short text excerpt."""
    if not isinstance(message, dict):
        return None, None
    reply = message.get("reply_to_message")
    if not isinstance(reply, dict):
        return None, None
    raw_id = reply.get("message_id")
    reply_id = int(raw_id) if isinstance(raw_id, int) else None
    text = reply.get("text") if isinstance(reply.get("text"), str) else None
    if not text and isinstance(reply.get("caption"), str):
        text = reply.get("caption")
    if not text:
        doc = reply.get("document")
        if isinstance(doc, dict) and doc.get("file_name"):
            text = f"[文档] {doc.get('file_name')}"
    excerpt = str(text or "").strip().replace("\r\n", "\n")[:300] or None
    return reply_id, excerpt


def extract_reply_date(message: dict[str, Any] | None) -> str | None:
    reply = (message or {}).get("reply_to_message")
    if not isinstance(reply, dict):
        return None
    try:
        return datetime.fromtimestamp(int(reply.get("date")), UTC).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def is_short_followup_candidate(
    text: str | None,
    *,
    reply_to_message_id: int | None,
) -> bool:
    """Cheap heuristic gate so likely reminders bypass the 10-char drop rule."""
    if reply_to_message_id is not None:
        return True
    raw = str(text or "").strip()
    if not raw:
        return False
    if "@" in raw:
        return True
    return bool(_FOLLOWUP_CUE_RE.search(raw))


def is_article_forward_muted(
    *,
    customer_name: str | None = None,
    chat_title: str | None = None,
    document_name: str | None = None,
    raw_text: str | None = None,
    source_url: str | None = None,
) -> bool:
    """Return True when a business article should be silently muted instead of forwarded to WeChat.

    Dedicated rule: articles from MSX whose title/filename/text contains "每日观察" are muted.
    """
    is_msx = any(
        _MSX_SOURCE_RE.search(str(source or ""))
        for source in (customer_name, chat_title)
    )
    if not is_msx:
        return False
    haystacks = (
        str(document_name or ""),
        str(raw_text or ""),
        unquote(str(source_url or "")),
    )
    return any(MSX_MUTED_ARTICLE_KEYWORD in text for text in haystacks)


def format_article_forward_text(
    *,
    customer_name: str | None,
    chat_title: str | None,
    source_url: str | None,
    raw_text: str | None,
    document_name: str | None = None,
) -> str:
    """Build WeChat forwarding text: '<客户群名称>有稿件\\n<链接>\\n<原话去@>'."""
    display = str(customer_name or "").strip() or str(chat_title or "").strip() or "商务客户"
    parts: list[str] = [f"{display}有稿件"]
    clean_url = str(source_url or "").strip()
    if clean_url:
        parts.append(clean_url)
    cleaned_raw = strip_at_mentions(str(raw_text or ""))
    if cleaned_raw:
        if clean_url:
            kept_lines: list[str] = []
            for line in cleaned_raw.splitlines():
                stripped_line = line.strip()
                if stripped_line == clean_url:
                    continue
                kept_lines.append(line)
            cleaned_raw = "\n".join(kept_lines).strip()
        if cleaned_raw:
            parts.append(cleaned_raw)
    elif document_name:
        parts.append(str(document_name).strip())
    return "\n".join(parts)


def resolve_docs_dir() -> Path:
    configured = (os.getenv("ODAILY_BUSINESS_NEWS_DOCS_DIR") or "").strip()
    base = Path(configured).expanduser() if configured else (get_paths().runtime_dir / "business_news_docs")
    return base.resolve()


def resolve_safe_document_path(raw_path: str | None) -> Path | None:
    """Ensure document_local_path exists strictly inside resolve_docs_dir()."""
    if not raw_path:
        return None
    docs_dir = resolve_docs_dir()
    try:
        candidate = Path(str(raw_path)).expanduser().resolve()
        candidate.relative_to(docs_dir)
    except (ValueError, OSError):
        return None
    if not candidate.is_file():
        return None
    return candidate


def cleanup_document_file(raw_path: str | None) -> bool:
    path = resolve_safe_document_path(raw_path)
    if path is None:
        return False
    try:
        path.unlink(missing_ok=True)
        return True
    except OSError:
        return False
