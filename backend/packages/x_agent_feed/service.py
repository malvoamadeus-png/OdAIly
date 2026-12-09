"""Read-only delivery service for the private X Agent extension."""

from __future__ import annotations

import hmac
import json
import logging
import os
import threading
from hashlib import sha256
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from packages.common.pg_native import PostgresMigration, apply_schema_migrations, connect_postgres

SCHEMA = "x_agent_feed"
APP_NAME = "odaily-x-agent-feed"
PAGE_SIZE = 100
INITIAL_PAGE_SIZE = 20
LOG = logging.getLogger(__name__)


class FeedStore:
    def initialize(self) -> None:
        sql = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        lead_v6_sql = Path(__file__).with_name("lead_v6.sql").read_text(encoding="utf-8")
        playbook_v2_sql = Path(__file__).with_name("playbook-v2.sql").read_text(encoding="utf-8")
        aggregate_sql = Path(__file__).with_name("aggregate.sql").read_text(encoding="utf-8")
        playbook_title_sql = Path(__file__).with_name("playbook-title-v3.sql").read_text(encoding="utf-8")
        with connect_postgres(schema=SCHEMA, application_name=APP_NAME) as connection:
            has_editor_feed = (
                connection.execute(
                    "SELECT to_regclass('main.editor_plugin_local_feed_items') AS table_oid"
                ).fetchone()["table_oid"]
                is not None
            )
        if not has_editor_feed:
            from packages.editor_plugin_postgres_local_store import PostgresEditorPluginLocalStore

            PostgresEditorPluginLocalStore.initialize_schema()
        with connect_postgres(schema=SCHEMA, application_name=APP_NAME) as connection:
            apply_schema_migrations(
                connection, schema=SCHEMA, migrations=(
                    PostgresMigration(1, "private_x_agent_feed", sha256(sql.encode()).hexdigest(),
                                      lambda conn: conn.execute(sql)),
                    PostgresMigration(2, "investment_lead_derive_v6", sha256(lead_v6_sql.encode()).hexdigest(),
                                      lambda conn: conn.execute(lead_v6_sql)),
                    PostgresMigration(3, "x_agent_feed_playbook_v2", sha256(playbook_v2_sql.encode()).hexdigest(),
                                      lambda conn: conn.execute(playbook_v2_sql)),
                    PostgresMigration(4, "x_agent_feed_telegram_aggregate", sha256(aggregate_sql.encode()).hexdigest(),
                                      lambda conn: conn.execute(aggregate_sql)),
                    PostgresMigration(5, "x_agent_feed_playbook_event_title", sha256(playbook_title_sql.encode()).hexdigest(),
                                      lambda conn: conn.execute(playbook_title_sql)),
                ),
            )
            # Idempotent after an interruption between migration and initial history import.
            # Never backfill an old result as a new event on subsequent service starts.
            with connection.transaction():
                if connection.execute("INSERT INTO x_agent_feed.bootstrap VALUES (true) ON CONFLICT DO NOTHING RETURNING singleton").fetchone():
                    connection.execute("""
                        SELECT x_agent_feed.record_lead(l.id, l.revision)
                        FROM hottopic.investment_leads l
                        WHERE l.last_substantive_at >= now() - interval '24 hours'
                    """)
                    connection.execute("""
                        SELECT x_agent_feed.record_call(p) FROM hottopic.x_agent_project_observations p
                        WHERE p.last_mentioned_at >= now() - interval '24 hours'
                    """)
                    connection.execute("""
                        SELECT x_agent_feed.record_aggregate(item)
                        FROM main.editor_plugin_local_feed_items item
                        WHERE item.feed_kind = 'telegram_aggregate'
                          AND item.occurred_at >= now() - interval '24 hours'
                    """)

    def poll(self, after: int | None) -> dict:
        with connect_postgres(schema=SCHEMA, application_name=APP_NAME) as connection:
            with connection.transaction():
                # Only already committed events receive delivery numbers. Serializing the
                # small publishing batch prevents a later commit from skipping a cursor.
                if connection.execute("SELECT 1 FROM events WHERE sequence IS NULL LIMIT 1").fetchone():
                    connection.execute("SELECT pg_advisory_xact_lock(hashtext('odaily:x-agent-feed:publish'))")
                    connection.execute("""
                        WITH pending AS MATERIALIZED (
                            SELECT event_key, created_at FROM events WHERE sequence IS NULL
                            ORDER BY created_at, event_key LIMIT 500
                        ), numbered AS MATERIALIZED (
                            SELECT event_key, nextval('x_agent_feed.event_sequence') AS sequence
                            FROM pending ORDER BY created_at, event_key
                        )
                        UPDATE events e SET sequence = n.sequence
                        FROM numbered n WHERE e.event_key = n.event_key AND e.sequence IS NULL
                    """)
                initial = after is None
                if initial:
                    after = int(connection.execute("SELECT COALESCE(MAX(sequence),0) AS cursor FROM events").fetchone()["cursor"])
                    rows = connection.execute("""
                        SELECT sequence, kind, item_id, occurred_at, payload FROM events
                        WHERE sequence <= %s AND created_at >= now() - interval '24 hours'
                          AND NOT (payload @> '{"deleted":true}'::jsonb)
                        ORDER BY sequence DESC LIMIT %s
                    """, (after, INITIAL_PAGE_SIZE)).fetchall()
                    rows.reverse()
                    page = rows
                    has_more = False
                else:
                    rows = connection.execute("""
                        SELECT sequence, kind, item_id, occurred_at, payload FROM events
                        WHERE sequence > %s AND created_at >= now() - interval '24 hours'
                        ORDER BY sequence LIMIT %s
                    """, (after, PAGE_SIZE + 1)).fetchall()
                    page = rows[:PAGE_SIZE]
                    has_more = len(rows) > PAGE_SIZE
        return {
            "items": [{"sequence": str(row["sequence"]), "kind": row["kind"],
                       "id": row["item_id"], "occurredAt": row["occurred_at"].isoformat(), **row["payload"]}
                      for row in page],
            "cursor": str(after if initial else page[-1]["sequence"] if page else after),
            "hasMore": has_more,
        }

    def sources(self, lead_id: str) -> list[dict]:
        with connect_postgres(schema=SCHEMA, application_name=APP_NAME) as connection:
            rows = connection.execute("""
                SELECT DISTINCT m.payload_json->>'url' AS url,
                       m.payload_json->>'author_screen_name' AS author,
                       left(m.payload_json->>'text', 4000) AS text, m.posted_at
                FROM hottopic.investment_lead_sources s
                JOIN hottopic.investment_lead_materials m
                  ON m.material_id=s.material_id AND m.content_hash=s.content_hash
                WHERE s.lead_id=%s ORDER BY m.posted_at DESC NULLS LAST LIMIT 30
            """, (lead_id,)).fetchall()
        return [{"url": r["url"], "author": r["author"], "text": r["text"],
                 "postedAt": r["posted_at"].isoformat() if r["posted_at"] else None} for r in rows]

    def prune(self) -> None:
        with connect_postgres(schema=SCHEMA, application_name=APP_NAME) as connection:
            connection.execute("""
                DELETE FROM events WHERE event_key IN (
                    SELECT event_key FROM events WHERE created_at < now() - interval '7 days'
                    ORDER BY created_at LIMIT 1000
                )
            """)


class FeedServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, store: FeedStore, token: str):
        self.store = store
        self.token = token
        super().__init__(address, FeedHandler)


class FeedHandler(BaseHTTPRequestHandler):
    server: FeedServer

    def do_GET(self) -> None:
        expected = f"Bearer {self.server.token}"
        supplied = self.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
            return
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        try:
            if url.path == "/x-agent-feed/items":
                raw = query.get("after", [None])[0]
                after = int(raw) if raw is not None else None
                if after is not None and not 0 <= after <= 2**63 - 1:
                    raise ValueError("invalid cursor")
                self.send_json(HTTPStatus.OK, self.server.store.poll(after))
            elif url.path == "/x-agent-feed/sources":
                lead_id = query.get("lead_id", [""])[0]
                if not lead_id or len(lead_id) > 100:
                    raise ValueError("invalid lead id")
                self.send_json(HTTPStatus.OK, {"sources": self.server.store.sources(lead_id)})
            else:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
        except ValueError:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_request"})
        except Exception:
            LOG.exception("X Agent feed read failed")
            self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "temporarily_unavailable"})

    def send_json(self, status: HTTPStatus, data: dict) -> None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_request(self, code="-", size="-") -> None:
        # Empty incremental polls are frequent. Only log unexpected server errors.
        if str(code).startswith("5"):
            super().log_request(code, size)


def run_server(host: str, port: int) -> None:
    token = os.environ.get("X_AGENT_FEED_TOKEN", "").strip()
    if len(token) < 32:
        raise RuntimeError("X_AGENT_FEED_TOKEN must be configured before starting the feed API")
    store = FeedStore()
    store.initialize()
    stop = threading.Event()

    def maintenance() -> None:
        while not stop.is_set():
            try:
                store.prune()
            except Exception:
                LOG.exception("X Agent feed cleanup failed")
            stop.wait(3600)

    with FeedServer((host, port), store, token) as server:
        threading.Thread(target=maintenance, daemon=True).start()
        try:
            server.serve_forever()
        finally:
            stop.set()
