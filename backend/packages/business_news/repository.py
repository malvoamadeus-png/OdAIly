from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from packages.common.storage import connect_sqlite, load_storage_settings

from .helpers import (
    MIN_TEXT_LENGTH,
    compact_text_length,
    extract_document_meta,
    extract_reply_context,
    extract_reply_date,
    is_short_followup_candidate,
)


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).isoformat()


def _cursor_key(bot_id: str | None) -> str:
    return f"last_update_id:{bot_id}" if bot_id else "last_update_id"


class BusinessNewsRepository:
    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        self.backend = "sqlite"
        self.initialize()

    def initialize(self) -> None:
        with connect_sqlite(self.database_path) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS business_telegram_groups (
                    chat_id TEXT PRIMARY KEY,
                    chat_title TEXT NOT NULL DEFAULT '',
                    chat_username TEXT,
                    customer_name TEXT NOT NULL DEFAULT '',
                    is_enabled INTEGER NOT NULL DEFAULT 0 CHECK (is_enabled IN (0, 1)),
                    discovered_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_message_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_business_telegram_groups_enabled
                    ON business_telegram_groups(is_enabled, discovered_at DESC);

                CREATE TABLE IF NOT EXISTS business_message_inbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    update_id INTEGER NOT NULL UNIQUE,
                    chat_id TEXT NOT NULL,
                    message_id INTEGER NOT NULL,
                    sender_id TEXT NOT NULL DEFAULT '',
                    sender_name TEXT NOT NULL DEFAULT '',
                    received_at TEXT NOT NULL,
                    message_date TEXT,
                    is_text INTEGER NOT NULL DEFAULT 0,
                    raw_text TEXT,
                    classification TEXT,
                    classification_reason TEXT,
                    writing_style TEXT,
                    writer4_title TEXT,
                    writer4_content TEXT,
                    writer2_title TEXT,
                    writer2_content TEXT,
                    source_url TEXT,
                    status TEXT NOT NULL,
                    status_reason TEXT,
                    push_result TEXT,
                    plugin_notice_result TEXT,
                    reply_to_message_id INTEGER,
                    reply_to_excerpt TEXT,
                    reply_to_message_date TEXT,
                    related_message_id INTEGER,
                    document_file_id TEXT,
                    document_name TEXT,
                    document_mime_type TEXT,
                    document_size INTEGER,
                    document_local_path TEXT,
                    forwarded_at TEXT,
                    forward_note TEXT,
                    article_ack_status TEXT,
                    article_ack_at TEXT,
                    article_ack_message_id INTEGER,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(chat_id, message_id),
                    FOREIGN KEY (chat_id) REFERENCES business_telegram_groups(chat_id)
                );
                CREATE INDEX IF NOT EXISTS idx_business_message_inbox_status
                    ON business_message_inbox(status, received_at, id);
                CREATE INDEX IF NOT EXISTS idx_business_message_inbox_chat_time
                    ON business_message_inbox(chat_id, received_at DESC, id DESC);
                CREATE INDEX IF NOT EXISTS idx_business_message_inbox_classification
                    ON business_message_inbox(classification, status, received_at DESC);

                CREATE TABLE IF NOT EXISTS business_telegram_recent_messages (
                    chat_id TEXT NOT NULL,
                    message_id INTEGER NOT NULL,
                    sender_id TEXT NOT NULL DEFAULT '',
                    received_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    text_content TEXT,
                    urls_json TEXT NOT NULL DEFAULT '[]',
                    PRIMARY KEY(chat_id, message_id)
                );
                CREATE INDEX IF NOT EXISTS idx_business_recent_messages_expiry
                    ON business_telegram_recent_messages(expires_at);

                CREATE TABLE IF NOT EXISTS business_telegram_state (
                    state_key TEXT PRIMARY KEY,
                    state_value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            existing_cols = {
                str(row[1])
                for row in conn.execute("PRAGMA table_info(business_message_inbox)").fetchall()
            }
            for col_name, col_type in (
                ("reply_to_message_id", "INTEGER"),
                ("reply_to_excerpt", "TEXT"),
                ("reply_to_message_date", "TEXT"),
                ("related_message_id", "INTEGER"),
                ("document_file_id", "TEXT"),
                ("document_name", "TEXT"),
                ("document_mime_type", "TEXT"),
                ("document_size", "INTEGER"),
                ("document_local_path", "TEXT"),
                ("forwarded_at", "TEXT"),
                ("forward_note", "TEXT"),
                ("article_ack_status", "TEXT"),
                ("article_ack_at", "TEXT"),
                ("article_ack_message_id", "INTEGER"),
            ):
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE business_message_inbox ADD COLUMN {col_name} {col_type}")

    def last_update_id(self, bot_id: str | None = None) -> int | None:
        state_key = _cursor_key(bot_id)
        with connect_sqlite(self.database_path) as conn:
            row = conn.execute(
                "SELECT state_value FROM business_telegram_state WHERE state_key=?",
                (state_key,),
            ).fetchone()
        return int(row[0]) if row else None

    def ingest_update(
        self,
        update: dict[str, Any],
        *,
        source_urls: list[str],
        link_only: bool = False,
        own_bot_id: str | None,
        startup_backfill: bool = False,
        bot_id: str | None = None,
        ignore_self_ack: tuple[str, str] | None = None,
    ) -> dict[str, Any] | None:
        update_id = update.get("update_id")
        if not isinstance(update_id, int):
            return None
        message = update.get("message")
        member_update = update.get("my_chat_member")
        payload = message if isinstance(message, dict) else member_update if isinstance(member_update, dict) else None
        chat = payload.get("chat") if isinstance(payload, dict) else None
        if not isinstance(chat, dict) or chat.get("type") not in {"group", "supergroup"}:
            self._save_cursor(update_id, bot_id)
            return None

        chat_id = str(chat.get("id") or "").strip()
        if not chat_id:
            self._save_cursor(update_id, bot_id)
            return None
        title = str(chat.get("title") or chat.get("username") or "").strip()
        username = str(chat.get("username") or "").strip() or None
        now = _now()
        message_id = message.get("message_id") if isinstance(message, dict) else None
        sender = message.get("from") if isinstance(message, dict) else None
        sender = sender if isinstance(sender, dict) else {}
        sender_chat = message.get("sender_chat") if isinstance(message, dict) else None
        sender_id = str(sender.get("id") or (sender_chat or {}).get("id") or "")
        sender_name = " ".join(
            str(sender.get(key) or "").strip()
            for key in ("first_name", "last_name")
            if str(sender.get(key) or "").strip()
        ) or str(sender.get("username") or (sender_chat or {}).get("title") or "").strip()
        text_content = None
        if isinstance(message, dict):
            text_content = message.get("text")
            if not isinstance(text_content, str):
                text_content = message.get("caption")
        if not isinstance(text_content, str) or not text_content.strip():
            text_content = None
        is_text = text_content is not None
        doc_meta = extract_document_meta(message)
        reply_to_message_id, reply_to_excerpt = extract_reply_context(message)
        is_self_ack = (
            ignore_self_ack is not None
            and doc_meta is None
            and bool(ignore_self_ack[0])
            and sender_id == str(ignore_self_ack[0])
            and str(text_content or "").strip() == str(ignore_self_ack[1]).strip()
        )
        should_ingest = (is_text or (doc_meta is not None)) and not is_self_ack

        with connect_sqlite(self.database_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            group_existed = conn.execute(
                "SELECT 1 FROM business_telegram_groups WHERE chat_id=?", (chat_id,)
            ).fetchone() is not None
            conn.execute(
                """INSERT INTO business_telegram_groups
                   (chat_id, chat_title, chat_username, discovered_at, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(chat_id) DO UPDATE SET
                     chat_title=CASE WHEN excluded.chat_title!='' THEN excluded.chat_title ELSE business_telegram_groups.chat_title END,
                     chat_username=COALESCE(excluded.chat_username, business_telegram_groups.chat_username),
                     updated_at=excluded.updated_at""",
                (chat_id, title, username, _iso(now), _iso(now)),
            )
            existing = conn.execute(
                "SELECT is_enabled FROM business_telegram_groups WHERE chat_id=?", (chat_id,)
            ).fetchone()
            enabled = bool(existing and existing[0])
            if isinstance(message, dict):
                conn.execute(
                    "UPDATE business_telegram_groups SET last_message_at=?,updated_at=? WHERE chat_id=?",
                    (_iso(now), _iso(now), chat_id),
                )
            if (
                isinstance(message, dict)
                and isinstance(message_id, int)
                and should_ingest
                and enabled
                and not startup_backfill
                and str(sender.get("id") or "") != str(own_bot_id or "")
            ):
                raw_text = text_content
                compact_length = compact_text_length(raw_text or "")
                if doc_meta is not None:
                    status, reason, stored_text = "pending", None, raw_text
                elif link_only:
                    status, reason, stored_text = "skipped_link", "纯链接内容，不生成快讯", None
                elif compact_length < MIN_TEXT_LENGTH:
                    if is_short_followup_candidate(raw_text, reply_to_message_id=reply_to_message_id):
                        status, reason, stored_text = "pending", "短消息命中催单线索，待轻量识别", raw_text
                    else:
                        status, reason, stored_text = "filtered_short", f"去掉空白、URL 和 @ 后不足 {MIN_TEXT_LENGTH} 字", None
                else:
                    status, reason, stored_text = "pending", None, raw_text
                message_date = message.get("date")
                try:
                    message_date_text = datetime.fromtimestamp(int(message_date), UTC).isoformat()
                except (TypeError, ValueError, OverflowError):
                    message_date_text = None
                conn.execute(
                    """INSERT OR IGNORE INTO business_message_inbox
                       (update_id,chat_id,message_id,sender_id,sender_name,received_at,message_date,
                        is_text,raw_text,source_url,status,status_reason,
                        reply_to_message_id,reply_to_excerpt,reply_to_message_date,
                        document_file_id,document_name,document_mime_type,document_size,
                        created_at,updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        update_id,
                        chat_id,
                        message_id,
                        sender_id,
                        sender_name,
                        _iso(now),
                        message_date_text,
                        int(is_text),
                        stored_text,
                        source_urls[0] if source_urls else None,
                        status,
                        reason,
                        reply_to_message_id,
                        reply_to_excerpt,
                        extract_reply_date(message),
                        doc_meta["file_id"] if doc_meta else None,
                        doc_meta["file_name"] if doc_meta else None,
                        doc_meta["mime_type"] if doc_meta else None,
                        doc_meta["file_size"] if doc_meta else None,
                        _iso(now),
                        _iso(now),
                    ),
                )
                expiry = _iso(now + timedelta(minutes=10))
                conn.execute(
                    """INSERT OR REPLACE INTO business_telegram_recent_messages
                       (chat_id,message_id,sender_id,received_at,expires_at,text_content,urls_json)
                       VALUES (?,?,?,?,?,?,?)""",
                    (
                        chat_id,
                        message_id,
                        sender_id,
                        _iso(now),
                        expiry,
                        raw_text,
                        json.dumps(source_urls if is_text else [], ensure_ascii=False),
                    ),
                )
            conn.execute("DELETE FROM business_telegram_recent_messages WHERE expires_at<?", (_iso(now),))
            conn.execute(
                """INSERT INTO business_telegram_state(state_key,state_value,updated_at)
                   VALUES(?,?,?)
                   ON CONFLICT(state_key) DO UPDATE SET
                     state_value=MAX(CAST(business_telegram_state.state_value AS INTEGER),CAST(excluded.state_value AS INTEGER)),
                     updated_at=excluded.updated_at""",
                (_cursor_key(bot_id), str(update_id), _iso(now)),
            )
        return {
            "chat_id": chat_id,
            "chat_title": title,
            "update_id": update_id,
            "message_id": message_id,
            "newly_discovered": not group_existed,
        }

    def _save_cursor(self, update_id: int, bot_id: str | None = None) -> None:
        with connect_sqlite(self.database_path) as conn:
            conn.execute(
                """INSERT INTO business_telegram_state(state_key,state_value,updated_at)
                   VALUES(?,?,?)
                   ON CONFLICT(state_key) DO UPDATE SET
                     state_value=MAX(CAST(business_telegram_state.state_value AS INTEGER),CAST(excluded.state_value AS INTEGER)),
                     updated_at=excluded.updated_at""",
                (_cursor_key(bot_id), str(update_id), _iso()),
            )

    def claim_pending(self, limit: int = 4) -> list[dict[str, Any]]:
        now = _iso()
        with connect_sqlite(self.database_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                """SELECT m.*,g.chat_title,g.customer_name FROM business_message_inbox m
                   JOIN business_telegram_groups g USING(chat_id)
                   WHERE m.status='pending' ORDER BY m.id LIMIT ?""",
                (max(1, min(32, int(limit))),),
            ).fetchall()
            ids = [row["id"] for row in rows]
            if ids:
                conn.executemany(
                    "UPDATE business_message_inbox SET status='processing',updated_at=? WHERE id=? AND status='pending'",
                    [(now, row_id) for row_id in ids],
                )
        return [dict(row) for row in rows]

    def discard_interrupted(self) -> int:
        with connect_sqlite(self.database_path) as conn:
            cursor = conn.execute(
                """UPDATE business_message_inbox
                   SET status='discarded_failure',status_reason='服务中断，按不重试规则丢弃',raw_text=NULL,updated_at=?
                   WHERE status IN ('processing','formatting','publishing')""",
                (_iso(),),
            )
        return cursor.rowcount

    def adjacent_urls(self, item: dict[str, Any]) -> tuple[list[str], list[str]]:
        with connect_sqlite(self.database_path) as conn:
            previous = conn.execute(
                """SELECT sender_id,urls_json FROM business_telegram_recent_messages
                   WHERE chat_id=? AND message_id<? AND expires_at>=?
                   ORDER BY message_id DESC LIMIT 1""",
                (item["chat_id"], item["message_id"], _iso()),
            ).fetchone()
            following = conn.execute(
                """SELECT sender_id,urls_json FROM business_telegram_recent_messages
                   WHERE chat_id=? AND message_id>? AND expires_at>=?
                   ORDER BY message_id LIMIT 1""",
                (item["chat_id"], item["message_id"], _iso()),
            ).fetchone()
        prev_urls = json.loads(previous["urls_json"] or "[]") if previous and previous["sender_id"] == item["sender_id"] else []
        next_urls = json.loads(following["urls_json"] or "[]") if following and following["sender_id"] == item["sender_id"] else []
        return prev_urls, next_urls

    def claim_articles_for_forward(self, limit: int = 5, *, peek: bool = False) -> list[dict[str, Any]]:
        capped = max(1, min(20, int(limit)))
        now = _iso()
        with connect_sqlite(self.database_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                """SELECT m.*, g.chat_title, g.customer_name
                   FROM business_message_inbox m
                   JOIN business_telegram_groups g USING(chat_id)
                   WHERE m.status='article_pending_forward'
                   ORDER BY m.id ASC LIMIT ?""",
                (capped,),
            ).fetchall()
            ids = [row["id"] for row in rows]
            if ids and not peek:
                conn.executemany(
                    "UPDATE business_message_inbox SET status='article_forwarding', updated_at=? WHERE id=? AND status='article_pending_forward'",
                    [(now, row_id) for row_id in ids],
                )
        return [dict(row) for row in rows]

    def get_message_for_document(self, inbox_id: int) -> dict[str, Any] | None:
        with connect_sqlite(self.database_path) as conn:
            row = conn.execute(
                """SELECT id, status, document_name, document_mime_type, document_size, document_local_path
                   FROM business_message_inbox WHERE id=?""",
                (int(inbox_id),),
            ).fetchone()
        return dict(row) if row is not None else None

    def ack_article_forward(
        self,
        inbox_id: int,
        *,
        ok: bool,
        note: str | None = None,
        muted: bool = False,
    ) -> dict[str, Any] | None:
        now = _iso()
        clean_note = str(note or "").strip()[:300] or None
        with connect_sqlite(self.database_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id, document_local_path FROM business_message_inbox WHERE id=?",
                (int(inbox_id),),
            ).fetchone()
            if row is None:
                return None
            old_doc_path = row["document_local_path"]
            if muted:
                conn.execute(
                    """UPDATE business_message_inbox
                       SET status='article_forward_muted',
                           status_reason=?,
                           forward_note=?,
                           document_local_path=NULL,
                           updated_at=?
                       WHERE id=?""",
                    (clean_note or "稿件已静默屏蔽，不转发微信群", clean_note, now, int(inbox_id)),
                )
            elif ok:
                conn.execute(
                    """UPDATE business_message_inbox
                       SET status='article_forwarded',
                           status_reason='稿件已转发微信群',
                           forwarded_at=?,
                           forward_note=?,
                           document_local_path=NULL,
                           updated_at=?
                       WHERE id=?""",
                    (now, clean_note, now, int(inbox_id)),
                )
            else:
                conn.execute(
                    """UPDATE business_message_inbox
                       SET status='article_forward_failed',
                           status_reason=?,
                           forward_note=?,
                           updated_at=?
                       WHERE id=?""",
                    (clean_note or "稿件转发失败", clean_note, now, int(inbox_id)),
                )
        return {
            "id": int(inbox_id),
            "status": "article_forward_muted" if muted else ("article_forwarded" if ok else "article_forward_failed"),
            "document_local_path": old_doc_path if (ok or muted) else None,
        }

    def lookup_recent_text(self, chat_id: str, message_id: int) -> str | None:
        with connect_sqlite(self.database_path) as conn:
            row = conn.execute(
                "SELECT text_content FROM business_telegram_recent_messages WHERE chat_id=? AND message_id=?",
                (str(chat_id), int(message_id)),
            ).fetchone()
        if row is None or not row["text_content"]:
            return None
        return str(row["text_content"]).strip()[:300] or None

    def request_context(self, item: dict[str, Any]) -> list[dict[str, Any]]:
        with connect_sqlite(self.database_path) as conn:
            rows = conn.execute(
                """SELECT message_id,sender_id,message_date,raw_text,writer2_title,source_url,classification,status
                   FROM business_message_inbox WHERE chat_id=? AND message_id<?
                   AND (raw_text IS NOT NULL OR writer2_title IS NOT NULL OR message_id=?)
                   ORDER BY CASE WHEN message_id=? THEN 0 ELSE 1 END,message_id DESC LIMIT 30""",
                (item["chat_id"], item["message_id"], item.get("reply_to_message_id"), item.get("reply_to_message_id")),
            ).fetchall()
        return [dict(row) for row in rows]

    def related_publication(self, chat_id: str, message_id: int) -> str:
        with connect_sqlite(self.database_path) as conn:
            tables = conn.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('newsflash_production_metadata','odaily_reference_items')"
            ).fetchone()[0]
            if tables != 2:
                return "未核实正式发布"
            row = conn.execute(
                """SELECT r.published_at FROM newsflash_production_metadata m
                   JOIN odaily_reference_items r ON r.source_item_id=m.odaily_id
                   WHERE m.delivery_key=? AND r.published_at IS NOT NULL""",
                (f"business-telegram:{chat_id}:{message_id}",),
            ).fetchone()
        return f"已正式发布（{row[0]}）" if row else "尚未查到正式发布记录"

    def claim_article_ack(self, inbox_id: int) -> bool:
        now = _iso()
        with connect_sqlite(self.database_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                """UPDATE business_message_inbox
                   SET article_ack_status='sending', updated_at=?
                   WHERE id=?
                     AND status IN ('article_pending_forward', 'article_forwarding', 'article_forwarded')
                     AND (article_ack_status IS NULL OR article_ack_status='')""",
                (now, int(inbox_id)),
            )
            return cursor.rowcount == 1

    def update_message(self, inbox_id: int, **fields: Any) -> None:
        allowed = {
            "classification",
            "classification_reason",
            "writing_style",
            "writer4_title",
            "writer4_content",
            "writer2_title",
            "writer2_content",
            "source_url",
            "status",
            "status_reason",
            "push_result",
            "plugin_notice_result",
            "raw_text",
            "reply_to_excerpt",
            "related_message_id",
            "document_local_path",
            "forwarded_at",
            "forward_note",
            "article_ack_status",
            "article_ack_at",
            "article_ack_message_id",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        updates["updated_at"] = _iso()
        assignments = ",".join(f"{key}=?" for key in updates)
        with connect_sqlite(self.database_path) as conn:
            conn.execute(
                f"UPDATE business_message_inbox SET {assignments} WHERE id=?",
                (*updates.values(), inbox_id),
            )

    def list_dashboard(self, payload: dict[str, Any]) -> dict[str, Any]:
        page = max(0, int(payload.get("page") or 0))
        page_size = max(1, min(100, int(payload.get("page_size") or 50)))
        filters: list[str] = ["m.status!='skipped_non_text'"]
        values: list[Any] = []
        for key, column in (("chat_id", "m.chat_id"), ("classification", "m.classification"), ("status", "m.status")):
            value = str(payload.get(key) or "").strip()
            if value:
                filters.append(f"{column}=?")
                values.append(value)
        date_from = str(payload.get("date_from") or "").strip()
        date_to = str(payload.get("date_to") or "").strip()
        if date_from:
            filters.append("m.received_at>=?")
            values.append(_date_boundary(date_from, end=False))
        if date_to:
            filters.append("m.received_at<?")
            values.append(_date_boundary(date_to, end=True))
        query = str(payload.get("query") or "").strip()[:120]
        if query:
            filters.append("(m.raw_text LIKE ? OR m.writer4_title LIKE ? OR m.writer4_content LIKE ? OR m.classification_reason LIKE ? OR g.chat_title LIKE ?)")
            values.extend([f"%{query}%"] * 5)
        where = " WHERE " + " AND ".join(filters) if filters else ""
        with connect_sqlite(self.database_path) as conn:
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM business_message_inbox m JOIN business_telegram_groups g USING(chat_id){where}",
                    values,
                ).fetchone()[0]
            )
            items = [
                dict(row)
                for row in conn.execute(
                    f"""SELECT m.*,g.chat_title,g.customer_name
                        FROM business_message_inbox m JOIN business_telegram_groups g USING(chat_id)
                        {where} ORDER BY m.received_at DESC,m.id DESC LIMIT ? OFFSET ?""",
                    (*values, page_size, page * page_size),
                ).fetchall()
            ]
            groups = [
                dict(row)
                for row in conn.execute(
                    """SELECT chat_id,chat_title,chat_username,customer_name,is_enabled,discovered_at,
                              updated_at,last_message_at
                       FROM business_telegram_groups ORDER BY discovered_at DESC,chat_title"""
                ).fetchall()
            ]
        return {"items": items, "groups": groups, "total": total, "page": page, "page_size": page_size}

    def save_group(self, *, chat_id: str, customer_name: str, enabled: bool) -> dict[str, Any]:
        clean_chat_id = str(chat_id or "").strip()
        clean_customer_name = str(customer_name or "").strip()[:80]
        if not clean_chat_id or not clean_customer_name:
            raise ValueError("chat_id 和客户名不能为空")
        with connect_sqlite(self.database_path) as conn:
            conn.execute(
                "UPDATE business_telegram_groups SET customer_name=?,is_enabled=?,updated_at=? WHERE chat_id=?",
                (clean_customer_name, int(bool(enabled)), _iso(), clean_chat_id),
            )
            row = conn.execute(
                """SELECT chat_id,chat_title,chat_username,customer_name,is_enabled,discovered_at,
                          updated_at,last_message_at
                   FROM business_telegram_groups WHERE chat_id=?""",
                (clean_chat_id,),
            ).fetchone()
        if row is None:
            raise ValueError("群尚未由 Telegram 自动发现")
        return dict(row)


def create_business_news_repository(database_path: Path | None = None):
    settings = load_storage_settings()
    if settings.backend == "postgres":
        if database_path is not None:
            raise ValueError("PostgreSQL business repository does not accept a SQLite path")
        from .postgres_repository import PostgresBusinessNewsRepository

        return PostgresBusinessNewsRepository()
    if database_path is None:
        from .storage import business_news_path

        database_path = business_news_path()
    return BusinessNewsRepository(database_path)


def _without_urls(text: str) -> str:
    return re.sub(r"https?://\S+", "", text, flags=re.IGNORECASE)


def _date_boundary(value: str, *, end: bool) -> str:
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        local_date = date.fromisoformat(value)
        if end:
            local_date += timedelta(days=1)
        boundary = datetime.combine(local_date, time.min, ZoneInfo("Asia/Shanghai"))
        return boundary.astimezone(UTC).isoformat()
    return value
