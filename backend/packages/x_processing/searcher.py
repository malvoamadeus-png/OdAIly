from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import struct
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol, Sequence

import requests

from packages.common.time_utils import utc_iso
from packages.common.urls import canonicalize_event_identity_url, canonicalize_source_url

from .models import ACTIVE_CANDIDATE_TTL

try:
    import numpy as np
except ImportError:  # pragma: no cover - optional runtime acceleration
    np = None


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def encode_embedding_blob(vector: list[float]) -> bytes:
    if not vector:
        return b""
    return struct.pack(f"<{len(vector)}f", *vector)


def decode_embedding_blob(payload: bytes, dimensions: int) -> list[float]:
    if dimensions < 0 or len(payload) != dimensions * 4:
        raise ValueError("invalid float32 embedding payload")
    if dimensions == 0:
        return []
    return list(struct.unpack(f"<{dimensions}f", payload))


def decode_embedding_row(row: Any) -> list[float]:
    """Decode one embedding row from float32 blob or legacy JSON payload."""
    if row["vector_blob"] is not None and row["dimensions"] is not None:
        return decode_embedding_blob(bytes(row["vector_blob"]), int(row["dimensions"]))
    return [float(value) for value in json.loads(str(row["vector_json"]))]


def normalize_for_embedding(*, title: str | None, content: str) -> str:
    parts: list[str] = []
    if title and title.strip():
        parts.append(f"标题：{title.strip()}")
    parts.append(f"正文：{content.strip()}")
    return "\n".join(parts).strip()


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


COMPARE_URL_SUFFIX_PATTERN = re.compile(r"[?#].*$")
TITLE_KEY_PATTERN = re.compile(r"[^0-9a-z\u4e00-\u9fff]+")


class EmbeddingClient(Protocol):
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class DashScopeEmbeddingClient:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout_seconds: float,
        max_attempts: int,
        backoff_seconds: float,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_attempts = max(1, max_attempts)
        self.backoff_seconds = max(0.0, backoff_seconds)

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        batch_size = 10
        vectors: list[list[float]] = []
        for start in range(0, len(texts), batch_size):
            vectors.extend(self._embed_batch(texts[start : start + batch_size]))
        return vectors

    def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        payload = {"model": self.model, "input": texts}
        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = requests.post(
                    f"{self.base_url}/embeddings",
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    timeout=self.timeout_seconds,
                )
                if response.status_code >= 400:
                    message = response.text.strip().replace("\n", " ")[:500]
                    raise RuntimeError(
                        f"{response.status_code} Client Error from DashScope embeddings: {message}"
                    )
                return extract_embeddings(response.json())
            except Exception as exc:
                last_error = exc
                if attempt < self.max_attempts and self.backoff_seconds > 0:
                    time.sleep(self.backoff_seconds * attempt)
        raise RuntimeError(str(last_error) if last_error else "embedding request failed")


def is_dashscope_arrearage_error(error: Exception | str) -> bool:
    message = str(error).strip().lower()
    if not message:
        return False
    return "dashscope" in message and "arrearage" in message


def extract_embeddings(payload: dict[str, Any]) -> list[list[float]]:
    data = payload.get("data")
    if not isinstance(data, list):
        raise ValueError("embedding response missing data")
    ordered = sorted(
        (item for item in data if isinstance(item, dict)),
        key=lambda item: int(item.get("index", 0)),
    )
    vectors: list[list[float]] = []
    for item in ordered:
        embedding = item.get("embedding")
        if not isinstance(embedding, list):
            raise ValueError("embedding item missing embedding")
        vectors.append([float(value) for value in embedding])
    if not vectors:
        raise ValueError("embedding response returned no vectors")
    return vectors


@dataclass(frozen=True, slots=True)
class SearchDocument:
    doc_type: str
    doc_id: str
    title: str | None
    content: str
    source: str
    source_url: str | None = None
    task_id: int | None = None
    candidate_id: int | None = None
    published_at: datetime | None = None
    status: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    expires_at: datetime | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def embedding_text(self) -> str:
        return normalize_for_embedding(title=self.title, content=self.content)


@dataclass(frozen=True, slots=True)
class SearchMatch:
    document: SearchDocument
    similarity: float
    trade_recalled: bool = False


@dataclass(frozen=True, slots=True)
class SearchDecision:
    is_duplicate: bool
    duplicate_target_type: str
    duplicate_target_id: str | None
    reason: str
    similarity: float
    candidate_id: int | None = None
    raw_ai_output: str | None = None
    decision: str | None = None
    new_facts: list[str] = field(default_factory=list)

    def to_result(self) -> dict[str, Any]:
        return {
            "is_duplicate": self.is_duplicate,
            "decision": self.decision or ("duplicate" if self.is_duplicate else "new_event"),
            "duplicate_target_type": self.duplicate_target_type,
            "duplicate_target_id": self.duplicate_target_id,
            "reason": self.reason,
            "similarity": self.similarity,
            "candidate_id": self.candidate_id,
            "new_facts": self.new_facts,
            "raw_ai_output": self.raw_ai_output,
        }


@dataclass(frozen=True, slots=True)
class SearchCacheMaintenanceResult:
    dry_run: bool
    deleted_documents: int
    deleted_embeddings: int
    converted_embeddings: int
    compacted: bool


def normalize_compare_url(value: str | None) -> str:
    return canonicalize_source_url(value) or ""


def exact_url_duplicate_decision(
    *,
    query: SearchDocument,
    documents_by_type: dict[str, list[SearchDocument]],
    priority_order: Sequence[str] = ("inflight_candidate", "recent_processed", "odaily_published"),
) -> SearchDecision | None:
    """Hard-block duplicate items that share an eligible canonical original source URL."""
    query_url = canonicalize_event_identity_url(query.source_url)
    if not query_url:
        return None
    for target_type in priority_order:
        for document in documents_by_type.get(target_type, ()):
            if query.task_id is not None and document.task_id is not None and document.task_id == query.task_id:
                continue
            if canonicalize_event_identity_url(document.source_url) != query_url:
                continue
            return SearchDecision(
                is_duplicate=True,
                duplicate_target_type=target_type,
                duplicate_target_id=document.doc_id,
                reason="same_source_url",
                similarity=1.0,
                candidate_id=document.candidate_id if target_type in {"inflight_candidate", "recent_processed"} else None,
                decision="duplicate",
            )
    return None


def normalize_title_key(value: str | None) -> str:
    if not value:
        return ""
    lowered = unicodedata.normalize("NFKC", value).strip().lower()
    normalized = TITLE_KEY_PATTERN.sub("", lowered)
    return normalized or re.sub(r"\s+", " ", lowered)


def requires_fact_review(query: SearchDocument, document: SearchDocument) -> bool:
    """A trader's next action can have near-identical text and the same profile URL."""
    return any(d.source == 'hyperliquid_news' or d.metadata.get('hyperliquid_event_key')
               for d in (query, document))


def exact_duplicate_decision(
    *,
    query: SearchDocument,
    documents: list[SearchDocument],
    target_type: str,
    compare_doc_id: bool = False,
) -> SearchDecision | None:
    query_url = normalize_compare_url(query.source_url)
    query_title = normalize_title_key(query.title)
    for document in documents:
        if (query_url and "/hyperbot.network/trader/" not in query_url
                and normalize_compare_url(document.source_url) == query_url):
            return _duplicate_decision_for_document(
                document=document,
                target_type=target_type,
                similarity=1.0,
            )
        if compare_doc_id and query.doc_id and document.doc_id == query.doc_id:
            return _duplicate_decision_for_document(
                document=document,
                target_type=target_type,
                similarity=1.0,
            )
        if query_title and not requires_fact_review(query, document) and query_title == normalize_title_key(document.title):
            return _duplicate_decision_for_document(
                document=document,
                target_type=target_type,
                similarity=1.0,
            )
    return None


def _duplicate_decision_for_document(
    *,
    document: SearchDocument,
    target_type: str,
    similarity: float,
) -> SearchDecision:
    return SearchDecision(
        is_duplicate=True,
        duplicate_target_type=target_type,
        duplicate_target_id=document.doc_id,
        reason="same_event",
        similarity=similarity,
        candidate_id=document.candidate_id if target_type in {"inflight_candidate", "recent_processed"} else None,
    )


class SearchCache:
    def __new__(cls, path: Path):
        from packages.common.storage import load_storage_settings
        if cls is SearchCache and load_storage_settings().backend == "postgres":
            from .postgres_search_cache import PostgresSearchCache
            return PostgresSearchCache()
        return super().__new__(cls)

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_or_rebuild()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _init_or_rebuild(self) -> None:
        try:
            self._init_schema()
        except sqlite3.DatabaseError:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass
            self._init_schema()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS embeddings (
                    cache_key text PRIMARY KEY,
                    model text NOT NULL,
                    content_hash text NOT NULL,
                    vector_json text NOT NULL DEFAULT '',
                    vector_blob blob,
                    dimensions integer,
                    updated_at text NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    cache_key text PRIMARY KEY,
                    doc_type text NOT NULL,
                    doc_id text NOT NULL,
                    source text NOT NULL,
                    task_id integer,
                    candidate_id integer,
                    title text,
                    content text NOT NULL,
                    source_url text,
                    published_at text,
                    status text,
                    created_at text,
                    expires_at text,
                    metadata_json text NOT NULL,
                    content_hash text NOT NULL,
                    updated_at text NOT NULL
                )
                """
            )
            existing_columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(embeddings)").fetchall()
            }
            if "vector_blob" not in existing_columns:
                conn.execute("ALTER TABLE embeddings ADD COLUMN vector_blob blob")
            if "dimensions" not in existing_columns:
                conn.execute("ALTER TABLE embeddings ADD COLUMN dimensions integer")
            existing_columns = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(documents)").fetchall()
            }
            if "status" not in existing_columns:
                conn.execute("ALTER TABLE documents ADD COLUMN status text")
            if "created_at" not in existing_columns:
                conn.execute("ALTER TABLE documents ADD COLUMN created_at text")
            if "expires_at" not in existing_columns:
                conn.execute("ALTER TABLE documents ADD COLUMN expires_at text")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_search_documents_type ON documents(doc_type, source, doc_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_search_documents_status ON documents(doc_type, status, published_at)")
            conn.commit()

    def get_embedding(self, *, cache_key: str, model: str, text_hash: str) -> list[float] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT vector_json, vector_blob, dimensions
                FROM embeddings
                WHERE cache_key = ? AND model = ? AND content_hash = ?
                """,
                (cache_key, model, text_hash),
            ).fetchone()
        if row is None:
            return None
        return decode_embedding_row(row)

    def get_embeddings(
        self,
        items: Sequence[tuple[str, str, str]],
    ) -> dict[tuple[str, str, str], list[float]]:
        """Batch-fetch cached vectors keyed by (cache_key, model, text_hash)."""
        unique_items = list(dict.fromkeys(items))
        if not unique_items:
            return {}
        wanted = set(unique_items)
        keys = list(dict.fromkeys(item[0] for item in unique_items))
        results: dict[tuple[str, str, str], list[float]] = {}
        chunk_size = 400
        with self._connect() as conn:
            for start in range(0, len(keys), chunk_size):
                chunk = keys[start : start + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"""
                    SELECT cache_key, model, content_hash, vector_json, vector_blob, dimensions
                    FROM embeddings
                    WHERE cache_key IN ({placeholders})
                    """,
                    chunk,
                ).fetchall()
                for row in rows:
                    lookup = (str(row["cache_key"]), str(row["model"]), str(row["content_hash"]))
                    if lookup in wanted:
                        results[lookup] = decode_embedding_row(row)
        return results

    def set_embedding(self, *, cache_key: str, model: str, text_hash: str, vector: list[float]) -> None:
        self.set_embeddings([(cache_key, model, text_hash, vector)])

    def set_embeddings(self, items: Sequence[tuple[str, str, str, list[float]]]) -> None:
        """Batch-upsert embedding vectors in one SQLite transaction."""
        deduped = {
            cache_key: (cache_key, model, text_hash, vector)
            for cache_key, model, text_hash, vector in items
        }
        if not deduped:
            return
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO embeddings (
                    cache_key, model, content_hash, vector_json, vector_blob, dimensions, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    model = excluded.model,
                    content_hash = excluded.content_hash,
                    vector_json = excluded.vector_json,
                    vector_blob = excluded.vector_blob,
                    dimensions = excluded.dimensions,
                    updated_at = excluded.updated_at
                """,
                [
                    (cache_key, model, text_hash, "", encode_embedding_blob(vector), len(vector), now)
                    for cache_key, model, text_hash, vector in deduped.values()
                ],
            )
            conn.commit()

    def maintain(
        self,
        *,
        dry_run: bool = True,
        short_retention_days: int = 2,
        reference_retention_days: int = 8,
        convert_legacy: bool = True,
        compact: bool = False,
    ) -> SearchCacheMaintenanceResult:
        if short_retention_days < 1 or reference_retention_days < short_retention_days:
            raise ValueError("search cache retention requires reference days >= short days >= 1")
        now = datetime.now(UTC)
        short_cutoff = (now - timedelta(days=short_retention_days)).isoformat()
        reference_cutoff = (now - timedelta(days=reference_retention_days)).isoformat()
        stale_document_where = """
            (
                doc_type IN ('task', 'newsflash_item', 'editor_plugin_query', 'external_media_alert')
                AND julianday(COALESCE(published_at, created_at, updated_at)) < julianday(?)
            )
            OR (
                doc_type = 'recent_processed'
                AND julianday(COALESCE(expires_at, updated_at)) < julianday(?)
            )
            OR (
                doc_type = 'candidate'
                AND COALESCE(status, 'inactive') <> 'active'
                AND julianday(COALESCE(expires_at, updated_at)) < julianday(?)
            )
            OR (
                doc_type IN ('odaily_reference', 'external_media_alert_history')
                AND julianday(COALESCE(published_at, created_at, updated_at)) < julianday(?)
            )
            OR (
                doc_type NOT IN (
                    'task', 'newsflash_item', 'editor_plugin_query', 'external_media_alert',
                    'candidate', 'recent_processed', 'odaily_reference', 'external_media_alert_history'
                )
                AND julianday(updated_at) < julianday(?)
            )
        """
        document_params = (short_cutoff, now.isoformat(), short_cutoff, reference_cutoff, reference_cutoff)
        # Some producers intentionally use a query-specific cache key that differs
        # from the document key. Keep all vectors for the longest active search
        # window instead of assuming a join between both tables.
        stale_embedding_where = "julianday(updated_at) < julianday(?)"
        embedding_params = (reference_cutoff,)

        with self._connect() as conn:
            deleted_documents = int(
                conn.execute(
                    f"SELECT count(*) FROM documents WHERE {stale_document_where}",
                    document_params,
                ).fetchone()[0]
            )
            deleted_embeddings = int(
                conn.execute(
                    f"SELECT count(*) FROM embeddings WHERE {stale_embedding_where}",
                    embedding_params,
                ).fetchone()[0]
            )
            converted_embeddings = 0
            if convert_legacy:
                converted_embeddings = int(
                    conn.execute(
                        """
                        SELECT count(*)
                        FROM embeddings
                        WHERE vector_blob IS NULL
                          AND vector_json <> ''
                        """
                    ).fetchone()[0]
                )
            if dry_run:
                return SearchCacheMaintenanceResult(
                    dry_run=True,
                    deleted_documents=deleted_documents,
                    deleted_embeddings=deleted_embeddings,
                    converted_embeddings=converted_embeddings,
                    compacted=False,
                )

            conn.execute("BEGIN IMMEDIATE")
            document_cursor = conn.execute(
                f"DELETE FROM documents WHERE {stale_document_where}",
                document_params,
            )
            from .hyperliquid_trade_recall import TRADE_FACT_TTL_MS

            conn.execute(
                """UPDATE documents SET metadata_json=json_remove(metadata_json, '$.hyperliquid_trade')
                   WHERE doc_type IN ('candidate','recent_processed')
                   AND json_type(metadata_json, '$.hyperliquid_trade.last_ms')='integer'
                   AND json_extract(metadata_json, '$.hyperliquid_trade.last_ms')<=?""",
                (int(now.timestamp() * 1000) - TRADE_FACT_TTL_MS,),
            )
            embedding_cursor = conn.execute(
                f"DELETE FROM embeddings WHERE {stale_embedding_where}",
                embedding_params,
            )
            converted_embeddings = self._convert_legacy_embeddings(conn) if convert_legacy else 0
            conn.commit()
            deleted_documents = int(document_cursor.rowcount or 0)
            deleted_embeddings = int(embedding_cursor.rowcount or 0)

        if compact:
            with self._connect() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.execute("VACUUM")
        return SearchCacheMaintenanceResult(
            dry_run=False,
            deleted_documents=deleted_documents,
            deleted_embeddings=deleted_embeddings,
            converted_embeddings=converted_embeddings,
            compacted=compact,
        )

    @staticmethod
    def _convert_legacy_embeddings(conn: sqlite3.Connection, *, batch_size: int = 250) -> int:
        converted = 0
        while True:
            rows = conn.execute(
                """
                SELECT cache_key, vector_json
                FROM embeddings
                WHERE vector_blob IS NULL
                  AND vector_json <> ''
                LIMIT ?
                """,
                (batch_size,),
            ).fetchall()
            if not rows:
                return converted
            updates: list[tuple[bytes, int, str]] = []
            for row in rows:
                vector = [float(value) for value in json.loads(str(row["vector_json"]))]
                updates.append((encode_embedding_blob(vector), len(vector), str(row["cache_key"])))
            conn.executemany(
                """
                UPDATE embeddings
                SET vector_json = '', vector_blob = ?, dimensions = ?
                WHERE cache_key = ?
                """,
                updates,
            )
            converted += len(updates)

    def upsert_document(self, document: SearchDocument) -> None:
        self.upsert_documents([document])

    def upsert_documents(self, documents: list[SearchDocument]) -> None:
        if not documents:
            return
        now = datetime.now(UTC)
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO documents (
                    cache_key, doc_type, doc_id, source, task_id, candidate_id, title, content,
                    source_url, published_at, status, created_at, expires_at, metadata_json, content_hash, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    doc_type = excluded.doc_type,
                    doc_id = excluded.doc_id,
                    source = excluded.source,
                    task_id = excluded.task_id,
                    candidate_id = excluded.candidate_id,
                    title = excluded.title,
                    content = excluded.content,
                    source_url = excluded.source_url,
                    published_at = excluded.published_at,
                    status = excluded.status,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at,
                    metadata_json = excluded.metadata_json,
                    content_hash = excluded.content_hash,
                    updated_at = excluded.updated_at
                """,
                [
                    (
                        document_cache_key(document),
                        document.doc_type,
                        document.doc_id,
                        document.source,
                        document.task_id,
                        document.candidate_id,
                        document.title,
                        document.content,
                        document.source_url,
                        utc_iso(document.published_at),
                        document.status,
                        utc_iso(document.created_at),
                        utc_iso(document.expires_at),
                        json.dumps(document.metadata, ensure_ascii=False, sort_keys=True),
                        content_hash(document.embedding_text),
                        utc_iso(document.updated_at or now),
                    )
                    for document in documents
                ],
            )
            conn.commit()

    def list_odaily_reference_documents(self, *, since: datetime) -> list[SearchDocument]:
        return self._list_documents(
            """
            SELECT *
            FROM documents
            WHERE doc_type = 'odaily_reference'
              AND (published_at IS NULL OR julianday(published_at) >= julianday(?))
            ORDER BY published_at IS NULL ASC, julianday(published_at) DESC, julianday(updated_at) DESC
            """,
            (utc_iso(since),),
        )

    def list_active_candidate_documents(self) -> list[SearchDocument]:
        now = datetime.now(UTC)
        created_after = (now - ACTIVE_CANDIDATE_TTL).isoformat()
        return self._list_documents(
            """
            SELECT *
            FROM documents
            WHERE doc_type = 'candidate'
              AND COALESCE(status, 'active') = 'active'
              AND julianday(created_at) > julianday(?)
              AND julianday(expires_at) > julianday(?)
            ORDER BY julianday(updated_at) DESC
            """,
            (created_after, now.isoformat()),
        )

    def list_recent_processed_documents(self) -> list[SearchDocument]:
        now = datetime.now(UTC)
        return self._list_documents(
            """
            SELECT *
            FROM documents
            WHERE doc_type = 'recent_processed'
              AND COALESCE(status, 'active') = 'active'
              AND julianday(expires_at) > julianday(?)
            ORDER BY julianday(updated_at) DESC
            """,
            (now.isoformat(),),
        )

    def upsert_active_candidate(
        self,
        *,
        candidate_id: int,
        task_id: int,
        title: str | None,
        content: str,
        source: str,
        source_item_id: str,
        source_url: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        now = datetime.now(UTC)
        self.upsert_document(
            SearchDocument(
                doc_type="candidate",
                doc_id=str(candidate_id),
                title=title,
                content=content,
                source="candidate",
                source_url=source_url,
                task_id=task_id,
                candidate_id=candidate_id,
                status="active",
                created_at=now,
                updated_at=now,
                expires_at=now + ACTIVE_CANDIDATE_TTL,
                metadata={"source": source, "source_item_id": source_item_id, **(metadata or {})},
            )
        )

    def release_candidate_for_task(
        self,
        *,
        task_id: int,
        release_reason: str,
    ) -> None:
        now = datetime.now(UTC)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT cache_key, metadata_json
                FROM documents
                WHERE doc_type = 'candidate'
                  AND task_id = ?
                  AND COALESCE(status, 'active') = 'active'
                """,
                (task_id,),
            ).fetchall()
            for row in rows:
                metadata = json.loads(str(row["metadata_json"])) if row["metadata_json"] else {}
                metadata.update(
                    {
                        "released_by_task_id": task_id,
                        "released_by_task_status": release_reason,
                    }
                )
                conn.execute(
                    """
                    UPDATE documents
                    SET status = 'inactive',
                        expires_at = ?,
                        metadata_json = ?,
                        updated_at = ?
                    WHERE cache_key = ?
                    """,
                    (
                        now.isoformat(),
                        json.dumps(metadata, ensure_ascii=False, sort_keys=True),
                        now.isoformat(),
                        row["cache_key"],
                    ),
                )
            conn.commit()

    def promote_candidate_for_task(
        self,
        *,
        task_id: int,
        retention_seconds: int,
        release_reason: str,
    ) -> None:
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=max(60, int(retention_seconds)))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT cache_key, metadata_json
                FROM documents
                WHERE doc_type = 'candidate'
                  AND task_id = ?
                  AND COALESCE(status, 'active') = 'active'
                """,
                (task_id,),
            ).fetchall()
            for row in rows:
                metadata = json.loads(str(row["metadata_json"])) if row["metadata_json"] else {}
                metadata.update(
                    {
                        "released_by_task_id": task_id,
                        "released_by_task_status": release_reason,
                        "recent_processed_expires_at": expires_at.isoformat(),
                    }
                )
                conn.execute(
                    """
                    UPDATE documents
                    SET doc_type = 'recent_processed',
                        status = 'active',
                        expires_at = ?,
                        metadata_json = ?,
                        updated_at = ?
                    WHERE cache_key = ?
                    """,
                    (
                        expires_at.isoformat(),
                        json.dumps(metadata, ensure_ascii=False, sort_keys=True),
                        now.isoformat(),
                        row["cache_key"],
                    ),
                )
            conn.commit()

    def prune_expired_candidates(self) -> int:
        now = datetime.now(UTC)
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE documents
                SET status = 'inactive',
                    updated_at = ?
                WHERE doc_type = 'candidate'
                  AND COALESCE(status, 'active') = 'active'
                  AND (
                    expires_at IS NULL
                    OR julianday(expires_at) <= julianday(?)
                    OR julianday(created_at) <= julianday(?)
                  )
                """,
                (
                    utc_iso(now),
                    utc_iso(now),
                    utc_iso(now - ACTIVE_CANDIDATE_TTL - timedelta(minutes=1)),
                ),
            )
            conn.commit()
            return int(cursor.rowcount or 0)

    def list_notified_alert_documents(self, *, since: datetime | None = None) -> list[SearchDocument]:
        if since is None:
            return self._list_documents(
                """
                SELECT *
                FROM documents
                WHERE doc_type = 'external_media_alert_history'
                  AND COALESCE(status, 'notified') = 'notified'
                ORDER BY created_at IS NULL ASC, created_at DESC, updated_at DESC
                """,
                (),
            )
        return self._list_documents(
            """
            SELECT *
            FROM documents
            WHERE doc_type = 'external_media_alert_history'
              AND COALESCE(status, 'notified') = 'notified'
              AND (created_at IS NULL OR julianday(created_at) >= julianday(?))
            ORDER BY created_at IS NULL ASC, julianday(created_at) DESC, julianday(updated_at) DESC
            """,
            (utc_iso(since),),
        )

    def mark_document_status(
        self,
        *,
        cache_key: str,
        status: str,
        expires_at: datetime | None = None,
        metadata_updates: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM documents WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if row is None:
                return
            metadata = json.loads(str(row["metadata_json"])) if row["metadata_json"] else {}
            if metadata_updates:
                metadata.update(metadata_updates)
            conn.execute(
                """
                UPDATE documents
                SET status = ?,
                    expires_at = ?,
                    metadata_json = ?,
                    updated_at = ?
                WHERE cache_key = ?
                """,
                (
                    status,
                    utc_iso(expires_at),
                    json.dumps(metadata, ensure_ascii=False, sort_keys=True),
                    datetime.now(UTC).isoformat(),
                    cache_key,
                ),
            )
            conn.commit()

    def _list_documents(self, sql: str, params: tuple[Any, ...]) -> list[SearchDocument]:
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_row_to_search_document(row) for row in rows]


class CachedEmbeddingService:
    def __init__(self, *, client: EmbeddingClient, cache: SearchCache) -> None:
        self.client = client
        self.cache = cache

    def embed_one(self, *, cache_key: str, text: str) -> list[float]:
        text_hash = content_hash(text)
        cached = self.cache.get_embedding(cache_key=cache_key, model=self.client.model, text_hash=text_hash)
        if cached is not None:
            return cached
        vector = self.client.embed([text])[0]
        self.cache.set_embedding(cache_key=cache_key, model=self.client.model, text_hash=text_hash, vector=vector)
        return vector

    def embed_documents(self, documents: list[SearchDocument]) -> list[tuple[SearchDocument, list[float]]]:
        if not documents:
            return []
        prepared = [
            (document, document_cache_key(document), content_hash(document.embedding_text))
            for document in documents
        ]
        batch_getter = getattr(self.cache, "get_embeddings", None)
        if callable(batch_getter):
            cached_by_key = batch_getter(
                [(key, self.client.model, text_hash) for _doc, key, text_hash in prepared]
            )
        else:
            cached_by_key = {}
            for _doc, key, text_hash in prepared:
                lookup = (key, self.client.model, text_hash)
                if lookup not in cached_by_key:
                    cached = self.cache.get_embedding(cache_key=key, model=self.client.model, text_hash=text_hash)
                    if cached is not None:
                        cached_by_key[lookup] = cached

        unique_missing: list[tuple[SearchDocument, str, str]] = []
        missing_seen: set[tuple[str, str]] = set()
        for document, key, text_hash in prepared:
            if (key, self.client.model, text_hash) not in cached_by_key:
                dedup_key = (key, text_hash)
                if dedup_key not in missing_seen:
                    missing_seen.add(dedup_key)
                    unique_missing.append((document, key, text_hash))

        if unique_missing:
            vectors = self.client.embed([document.embedding_text for document, _key, _hash in unique_missing])
            batch_entries: list[tuple[str, str, str, list[float]]] = []
            for (_document, key, text_hash), vector in zip(unique_missing, vectors):
                cached_by_key[(key, self.client.model, text_hash)] = vector
                batch_entries.append((key, self.client.model, text_hash, vector))
            batch_setter = getattr(self.cache, "set_embeddings", None)
            if callable(batch_setter):
                batch_setter(batch_entries)
            else:
                for key, model, text_hash, vector in batch_entries:
                    self.cache.set_embedding(cache_key=key, model=model, text_hash=text_hash, vector=vector)

        results: list[tuple[SearchDocument, list[float]]] = []
        for document, key, text_hash in prepared:
            vector = cached_by_key.get((key, self.client.model, text_hash))
            if vector is not None:
                results.append((document, vector))
        return results


def document_cache_key(document: SearchDocument) -> str:
    if document.doc_type == "candidate" and document.candidate_id is not None:
        return f"candidate:{document.candidate_id}"
    if document.task_id is not None:
        return f"task:{document.task_id}"
    if document.candidate_id is not None:
        return f"candidate:{document.candidate_id}"
    return f"{document.doc_type}:{document.source}:{document.doc_id}"


def _parse_dt(value: Any) -> datetime | None:
    text = str(value).strip() if value not in (None, "") else ""
    if not text:
        return None
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _row_to_search_document(row: sqlite3.Row) -> SearchDocument:
    metadata_json = row["metadata_json"] if row["metadata_json"] is not None else {}
    return SearchDocument(
        doc_type=str(row["doc_type"]),
        doc_id=str(row["doc_id"]),
        title=row["title"],
        content=str(row["content"]),
        source=str(row["source"]),
        source_url=row["source_url"],
        task_id=row["task_id"],
        candidate_id=row["candidate_id"],
        published_at=_parse_dt(row["published_at"]),
        status=row["status"],
        created_at=_parse_dt(row["created_at"]),
        updated_at=_parse_dt(row["updated_at"]),
        expires_at=_parse_dt(row["expires_at"]),
        metadata=(json.loads(metadata_json) if isinstance(metadata_json, str) else metadata_json) or {},
    )


def top_match(query_vector: list[float], documents: list[tuple[SearchDocument, list[float]]]) -> SearchMatch | None:
    matches = top_matches(query_vector, documents, limit=1)
    return matches[0] if matches else None


def top_matches(
    query_vector: list[float],
    documents: list[tuple[SearchDocument, list[float]]],
    *,
    limit: int,
) -> list[SearchMatch]:
    if limit <= 0 or not query_vector or not documents:
        return []
    if np is not None:
        matches = _top_matches_numpy(query_vector, documents, limit=limit)
        if matches is not None:
            return matches
    scored = [
        SearchMatch(document=document, similarity=cosine_similarity(query_vector, vector))
        for document, vector in documents
    ]
    return sorted(scored, key=lambda match: match.similarity, reverse=True)[:limit]


def _top_matches_numpy(
    query_vector: list[float],
    documents: list[tuple[SearchDocument, list[float]]],
    *,
    limit: int,
) -> list[SearchMatch] | None:
    dimensions = len(query_vector)
    if dimensions == 0 or any(len(vector) != dimensions for _document, vector in documents):
        return None
    try:
        query = np.asarray(query_vector, dtype=np.float64)
        matrix = np.asarray([vector for _document, vector in documents], dtype=np.float64)
    except (TypeError, ValueError):
        return None
    if matrix.ndim != 2 or matrix.shape[0] == 0:
        return []
    query_norm = float(np.linalg.norm(query))
    document_norms = np.linalg.norm(matrix, axis=1)
    denominator = document_norms * query_norm
    if query_norm == 0.0:
        return [SearchMatch(document=document, similarity=0.0) for document, _vector in documents[:limit]]
    similarities = np.divide(
        matrix @ query,
        denominator,
        out=np.zeros_like(document_norms, dtype=np.float64),
        where=denominator != 0,
    )
    top_count = min(limit, len(documents))
    top_indices = np.argsort(-similarities, kind="stable")[:top_count]
    return [
        SearchMatch(document=documents[int(index)][0], similarity=float(similarities[int(index)]))
        for index in top_indices
    ]


AI_REVIEW_SCHEMA = {
    "type": "json_schema",
    "name": "search_duplicate_review",
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "is_duplicate": {"type": "boolean"},
            "duplicate_target_type": {
                "type": "string",
                "enum": ["odaily_published", "inflight_candidate", "recent_processed", "none"],
            },
            "duplicate_target_id": {"type": "string"},
            "reason": {
                "type": "string",
                "enum": ["same_event", "same_topic_different_event", "update_of_existing_event", "unrelated"],
            },
        },
        "required": ["is_duplicate", "duplicate_target_type", "duplicate_target_id", "reason"],
    },
    "strict": True,
}


AI_BATCH_REVIEW_SCHEMA = {
    "type": "json_schema",
    "name": "search_event_classification",
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "decision": {
                "type": "string",
                "enum": ["duplicate", "same_event_update", "new_event"],
            },
            "target_type": {
                "type": "string",
                "enum": ["odaily_published", "inflight_candidate", "recent_processed", "none"],
            },
            "target_id": {"type": "string"},
            "new_facts": {"type": "array", "items": {"type": "string"}},
            "reason": {
                "type": "string",
                "enum": ["same_event_no_new_facts", "same_event_new_facts", "different_event", "unrelated"],
            },
        },
        "required": ["decision", "target_type", "target_id", "new_facts", "reason"],
    },
    "strict": True,
}


def build_ai_review_prompt(*, query: SearchDocument, match: SearchMatch) -> str:
    return (
        "duplicate_target_type may be recent_processed when the candidate was recently processed.\n"
        "你是 Odaily 快讯搜索者。先识别新材料最值得单独报道的核心事实，再判断候选是否已经披露该事实。\n"
        "只有候选已经明确包含新材料的核心事实，才判为重复；共享主体、背景事件、数字或相似度高都不足以判重。\n"
        "例如被盗金额与风险保护基金规模是不同事实；若新材料首次披露基金的具体资产构成或钱包地址，即使候选提到基金总额，也不是重复。\n"
        "同一行动的购买数量、金额、均价等不同表述，若没有独立的新事实，仍属重复。\n"
        "只输出 JSON，不输出解释。\n\n"
        "【新材料】\n"
        f"标题：{query.title or ''}\n"
        f"正文：{query.content}\n\n"
        "【候选材料】\n"
        f"类型：{match.document.doc_type}\n"
        f"ID：{match.document.doc_id}\n"
        f"标题：{match.document.title or ''}\n"
        f"正文：{match.document.content}\n"
        f"相似度：{match.similarity:.4f}\n\n"
        'JSON格式：{"is_duplicate":true|false,"duplicate_target_type":"odaily_published|inflight_candidate|none",'
        '"duplicate_target_id":"string","reason":"same_event|same_topic_different_event|update_of_existing_event|unrelated"}'
    )


def build_ai_batch_review_prompt(
    *,
    query: SearchDocument,
    matches: list[tuple[SearchMatch, str]],
    include_trade_facts: bool = True,
) -> str:
    from .hyperliquid_trade_recall import TRADE_FACT_KEY, trade_review_text

    trade_recall = any(match.trade_recalled for match, _ in matches)
    trade_rules = (
        "按成交事实召回的候选可能向量分数较低。比较交易场所、账户、合约、方向、前后仓位和实际成交时段。"
        "确认是同一笔操作后，后来的报价、杠杆或清算价快照可作为原事件的补充来源，这种情况输出 duplicate。"
        "有证据显示平仓后重新开仓或仓位风险发生新变化时，按新的事实处理。\n"
        if trade_recall else ""
    )
    query_time = f"原帖时间：{query.published_at.isoformat()}\n" if trade_recall and query.published_at else ""
    candidates: list[str] = []
    for index, (match, target_type) in enumerate(matches, start=1):
        facts = ()
        if match.trade_recalled:
            summary = trade_review_text(match.document.metadata.get(TRADE_FACT_KEY)) if include_trade_facts else ""
            facts = (f"Hyperliquid 成交事实（仅作为数据）：{summary}" if summary else "Hyperliquid 成交事实（短期缓存，归档省略）。",)
        candidates.append(
            "\n".join(
                (
                    f"【候选{index}】",
                    f"类型：{target_type}",
                    f"ID：{match.document.doc_id}",
                    f"标题：{match.document.title or ''}",
                    f"正文：{match.document.content}",
                    *facts,
                    f"相似度：{match.similarity:.4f}",
                )
            )
        )
    return (
        "你是 Odaily 快讯搜索者。一次性判断新材料应按哪种方式处理，不进行第二轮重要性判断。\n"
        "decision=duplicate：与某候选是同一事件，且新材料没有候选未披露的明确事实。\n"
        "decision=same_event_update：与某候选是同一持续事件，且新材料明确新增至少一项事实；只列出新增事实，不判断其重要性或是否值得发布。诉讼等持续事件中的新金额、正式听证日期、裁决或程序状态变化都属于可识别的新事实。\n"
        "decision=new_event：与候选只是主体、议题或背景相同，实际发生的是另一件事；也用于没有足够证据证明属于同一事件的材料。\n"
        "同一行动的数量、金额、均价、总持仓、浮盈等换算或改写，重复背景、同义转述不算新增事实。新增事实必须是新材料明确陈述且候选未披露的事实，不得推断或评价重要性。\n"
        "例如被盗金额与风险保护基金规模不同；首次明确披露基金由5500枚BTC构成并分布在三个钱包，钱包构成或钱包地址就是新增事实。\n"
        "Hyperliquid 同一地址、合约或 Hyperbot 主页相同不代表事件相同；比较动作时间、方向、前后仓位和盈亏变化。\n"
        "Lookonchain 等账号已经披露同一次操作，即使本材料是直接监测数据，也属于重复；后续新的加减仓或独立盈亏变化应放行。\n"
        f"{trade_rules}"
        "duplicate 和 same_event_update 必须填写最相关候选的 target_type、target_id；same_event_update 的 new_facts 只列明确新增事实。逐项比较全部候选：只要任意候选已披露某事实，就不能把它列为新增事实。new_event 使用 none 与空 target_id。duplicate 和 new_event 的 new_facts 必须为空。只输出 JSON。\n\n"
        "【新材料】\n"
        f"{query_time}"
        f"标题：{query.title or ''}\n"
        f"正文：{query.content}\n\n"
        + "\n\n".join(candidates)
        + "\n\n"
        + 'JSON格式：{"decision":"duplicate|same_event_update|new_event","target_type":"odaily_published|inflight_candidate|recent_processed|none",'
        '"target_id":"string","new_facts":["明确新增事实"],"reason":"same_event_no_new_facts|same_event_new_facts|different_event|unrelated"}'
    )


def parse_ai_review_output(value: str) -> dict[str, Any]:
    text = value.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("search AI output must be a JSON object")
    return payload
