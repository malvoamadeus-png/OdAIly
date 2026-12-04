from __future__ import annotations

from pathlib import Path
from typing import Any

from packages.common.paths import get_paths
from packages.common.storage import connect_sqlite_readonly, load_storage_settings
from packages.system_observability.runtime import system_observability_directory


SAMPLES_PER_LABEL = 3
MAX_CONTENT_CHARS = 1200


def load_recent_faust_feedback(*, source_item_id: str) -> list[dict[str, str]]:
    """Return only human-confirmed fact-audit examples for prompt calibration."""
    try:
        settings = load_storage_settings()
        if settings.backend == "postgres":
            rows = _postgres_rows(source_item_id)
        else:
            paths = get_paths()
            directory = system_observability_directory(paths.runtime_dir or paths.data_dir / "runtime")
            path = directory / "ai_text_self_upgrade.sqlite"
            if not path.exists():
                return []
            rows = _sqlite_rows(path, source_item_id)
    except Exception as exc:
        print(f"[odaily] Faust calibration examples unavailable: {type(exc).__name__}: {exc}", flush=True)
        return []

    examples = []
    for row in rows:
        decision = str(row.get("human_resolution") or "")
        if decision not in {"reviewer_correct", "writer_correct"}:
            continue
        examples.append({
            "human_result": "confirmed_reviewer_issue" if decision == "reviewer_correct" else "confirmed_over_review",
            "published_title": _clip(row.get("audited_title"), 240),
            "published_text": _clip(row.get("audited_content"), MAX_CONTENT_CHARS),
            "reviewer_reason": _clip(row.get("fact_reason"), 500),
            "reviewer_summary": _clip(row.get("fact_summary"), 400),
            "original_excerpt": _clip(row.get("fact_original_text"), 700),
            "human_note": _clip(row.get("decision_note"), 300),
        })
    return examples


def _clip(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _postgres_rows(source_item_id: str) -> list[dict[str, Any]]:
    from packages.common.pg_native import connect_postgres

    rows: list[dict[str, Any]] = []
    with connect_postgres(schema="system_observability", application_name="odaily-fact-auditor-faust-feedback") as conn:
        if conn.execute("SELECT to_regclass('system_observability.ai_text_self_upgrade_items') AS table_name").fetchone()["table_name"] is None:
            return []
        for decision in ("reviewer_correct", "writer_correct"):
            found = conn.execute(
                """SELECT human_resolution,audited_title,audited_content,fact_reason,fact_summary,
                          fact_original_text,decision_note,decided_at,created_at
                   FROM ai_text_self_upgrade_items
                   WHERE source_type='fact_auditor' AND human_resolution=%s
                     AND (%s='' OR source_item_id<>%s)
                   ORDER BY COALESCE(decided_at,created_at) DESC,id DESC LIMIT %s""",
                (decision, source_item_id, source_item_id, SAMPLES_PER_LABEL),
            ).fetchall()
            rows.extend(dict(row) for row in found)
    rows.sort(key=lambda row: row.get("decided_at") or row.get("created_at"), reverse=True)
    return rows[: SAMPLES_PER_LABEL * 2]


def _sqlite_rows(path: Path, source_item_id: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with connect_sqlite_readonly(path) as conn:
        tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "ai_text_self_upgrade_items" not in tables:
            return []
        columns = {str(row["name"]) for row in conn.execute("PRAGMA table_info(ai_text_self_upgrade_items)")}
        if not {"human_resolution", "fact_reason", "fact_summary", "fact_original_text"} <= columns:
            return []
        for decision in ("reviewer_correct", "writer_correct"):
            found = conn.execute(
                """SELECT human_resolution,audited_title,audited_content,fact_reason,fact_summary,
                          fact_original_text,decision_note,decided_at,created_at
                   FROM ai_text_self_upgrade_items
                   WHERE source_type='fact_auditor' AND human_resolution=?
                     AND (?='' OR source_item_id<>?)
                   ORDER BY COALESCE(decided_at,created_at) DESC,id DESC LIMIT ?""",
                (decision, source_item_id, source_item_id, SAMPLES_PER_LABEL),
            ).fetchall()
            rows.extend(dict(row) for row in found)
    rows.sort(key=lambda row: row.get("decided_at") or row.get("created_at"), reverse=True)
    return rows[: SAMPLES_PER_LABEL * 2]
