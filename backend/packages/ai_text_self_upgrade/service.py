from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from packages.auditor.repository import calculate_content_hash
from packages.common.llm_compat import uses_deepseek_chat_compat
from packages.common.storage import connect_sqlite_readonly, load_storage_settings
from packages.common.text import normalize_multiline_text
from packages.x_processing.ai_client import (
    FallbackTextResult,
    OpenAIResponsesClient,
    TextGenerationClient,
    generate_text_with_fallback,
)
from packages.x_processing.formatter import ODAILY_PREFIX, _normalize_content_spaces

from .prompts import (
    MODEL,
    OUTPUT_SCHEMA,
    PROMPT_VERSION,
    build_prompt,
    parse_output,
    resolve_fallback_model,
    resolve_fallback_reasoning_effort,
    resolve_model,
)
from .proposal_prompts import PROPOSAL_SCHEMA, apply_patch, build_proposal_prompt, parse_proposals
from .repository import AITextSelfUpgradeRepository

if TYPE_CHECKING:
    from packages.common.config import XProcessingSettings


BEIJING = ZoneInfo("Asia/Shanghai")
OFFPEAK_START = time(4, 30)
OFFPEAK_END = time(8, 30)
PROPOSAL_ANCHOR_TIME = time(5, 0)


def is_offpeak_window(now: datetime | None = None) -> bool:
    """Return True during the 04:30-08:30 Asia/Shanghai off-peak batch window."""
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    local = current.astimezone(BEIJING)
    return OFFPEAK_START <= local.time() < OFFPEAK_END


def next_offpeak_proposal_at(now: datetime) -> datetime:
    """Anchor the next 48-hour proposal induction to Beijing 05:00 two days after the current run date."""
    current = now if now.tzinfo else now.replace(tzinfo=UTC)
    local = current.astimezone(BEIJING)
    target_date = local.date() + timedelta(days=2)
    return datetime.combine(target_date, PROPOSAL_ANCHOR_TIME, tzinfo=BEIJING).astimezone(UTC)


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() not in {"0", "false", "no", "off"}


def create_ai_text_self_upgrade_client(
    x_settings: XProcessingSettings,
    *,
    timeout_seconds: float | None = None,
    model: str | None = None,
) -> OpenAIResponsesClient:
    """Build the LLM client for Faust case review and prompt induction matching the resolved model provider."""
    resolved_model = resolve_model(model)
    is_deepseek = uses_deepseek_chat_compat(resolved_model)
    if is_deepseek:
        api_key = (
            os.getenv("AI_TEXT_SELF_UPGRADE_OPENAI_API_KEY")
            or os.getenv("ODAILY_LLM_API_KEY")
            or os.getenv("LITELLM_MASTER_KEY")
            or x_settings.openai_api_key
            or ""
        ).strip()
        base_url = (
            os.getenv("AI_TEXT_SELF_UPGRADE_OPENAI_BASE_URL")
            or os.getenv("ODAILY_LLM_BASE_URL")
            or str(x_settings.openai_base_url)
        ).strip()
        api_style = (os.getenv("AI_TEXT_SELF_UPGRADE_OPENAI_API_STYLE") or "chat_completions").strip()
        chat_mode = (os.getenv("AI_TEXT_SELF_UPGRADE_CHAT_RESPONSE_FORMAT_MODE") or "json_object").strip()
        append_schema = _env_bool("AI_TEXT_SELF_UPGRADE_APPEND_JSON_SCHEMA_TO_PROMPT", True)
    else:
        api_key = (
            os.getenv("AI_TEXT_SELF_UPGRADE_OPENAI_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or x_settings.openai_api_key
            or ""
        ).strip()
        base_url = (
            os.getenv("AI_TEXT_SELF_UPGRADE_OPENAI_BASE_URL")
            or os.getenv("OPENAI_BASE_URL")
            or str(x_settings.openai_base_url)
        ).strip()
        api_style = (
            os.getenv("AI_TEXT_SELF_UPGRADE_OPENAI_API_STYLE")
            or os.getenv("OPENAI_API_STYLE")
            or ("responses" if os.getenv("OPENAI_BASE_URL") else x_settings.openai_api_style)
        ).strip()
        chat_mode = (os.getenv("AI_TEXT_SELF_UPGRADE_CHAT_RESPONSE_FORMAT_MODE") or "json_schema").strip()
        append_schema = _env_bool("AI_TEXT_SELF_UPGRADE_APPEND_JSON_SCHEMA_TO_PROMPT", False)
    if not api_key:
        raise RuntimeError("Missing AI text self-upgrade OpenAI API key")
    return OpenAIResponsesClient(
        api_key=api_key,
        base_url=base_url,
        api_style=api_style,
        timeout_seconds=timeout_seconds or x_settings.request_timeout_seconds,
        max_attempts=x_settings.retry.max_attempts,
        backoff_seconds=x_settings.retry.backoff_seconds,
        omit_reasoning_effort=_env_bool("AI_TEXT_SELF_UPGRADE_OMIT_REASONING_EFFORT", False),
        omit_response_format=_env_bool("AI_TEXT_SELF_UPGRADE_OMIT_RESPONSE_FORMAT", False),
        chat_response_format_mode=chat_mode,
        append_json_schema_to_prompt=append_schema,
    )


def build_ai_text_self_upgrade_clients(
    x_settings: XProcessingSettings,
    *,
    timeout_seconds: float | None = None,
) -> tuple[OpenAIResponsesClient, OpenAIResponsesClient | None, str | None, str | None]:
    """Build primary and DeepSeek fallback clients for Faust."""
    primary_model = resolve_model()
    primary_client = create_ai_text_self_upgrade_client(
        x_settings, timeout_seconds=timeout_seconds, model=primary_model,
    )
    fallback_model = resolve_fallback_model(primary_model=primary_model)
    fallback_effort = resolve_fallback_reasoning_effort()
    fallback_client = (
        create_ai_text_self_upgrade_client(
            x_settings, timeout_seconds=timeout_seconds, model=fallback_model,
        )
        if fallback_model and fallback_model != primary_model
        else None
    )
    return primary_client, fallback_client, fallback_model, fallback_effort


PROMPT_PROPOSAL_CASE_BATCH_SIZE = 40


def _decode(value: Any, default: Any) -> Any:
    if isinstance(value, (dict, list, int, float, bool)):
        return value
    try:
        return json.loads(str(value)) if value not in (None, "") else default
    except (TypeError, json.JSONDecodeError):
        return default


def _fetch_postgres_pages(
    connect: Any,
    query: str,
    params: tuple[Any, ...],
    *,
    key_columns: tuple[str, str],
    page_size: int = 500,
) -> list[Any]:
    rows: list[Any] = []
    last_key: tuple[Any, Any] | None = None
    while True:
        page_query = f"SELECT * FROM ({query}) AS source_page"
        page_params = params
        if last_key is not None:
            page_query += f" WHERE ({key_columns[0]}, {key_columns[1]}) < (%s, %s)"
            page_params += last_key
        page_query += f" ORDER BY {key_columns[0]} DESC, {key_columns[1]} DESC LIMIT %s"
        with connect() as conn:
            page = conn.execute(page_query, (*page_params, page_size)).fetchall()
        if not page:
            return rows
        rows.extend(page)
        last_key = (page[-1][key_columns[0]], page[-1][key_columns[1]])


def case_key(source_type: str, source_item_id: str, content_hash: str) -> str:
    prefix = "" if source_type == "text_auditor" else f"{source_type}\n"
    return hashlib.sha256(f"{prefix}{source_item_id}\n{content_hash}".encode("utf-8")).hexdigest()


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _fact_review_brief(value: Any) -> dict[str, Any]:
    result = _object(value)
    stages = _object(result.get("stages"))
    brief_stages: dict[str, Any] = {}
    for stage_name in ("screening", "comparison", "external"):
        stage = _object(stages.get(stage_name))
        stage_result = _object(stage.get("result"))
        if not stage_result:
            continue
        brief: dict[str, Any] = {
            key: stage_result[key]
            for key in ("status", "summary", "reason", "issues", "questions", "suggestions", "findings")
            if key in stage_result
        }
        if stage_name == "external":
            brief["sources"] = stage.get("sources") or []
        brief_stages[stage_name] = brief
    return {
        "status": result.get("status"),
        "summary": result.get("summary"),
        "reason": result.get("reason"),
        "questions": result.get("questions") or [],
        "stages": brief_stages,
    }


def build_fact_manual_rejection_case(
    row: dict[str, Any],
    writer_task: dict[str, Any] | None,
    *,
    actor: str,
    authoring_path: str,
) -> dict[str, Any]:
    title = str(row.get("title") or "")
    content = str(row.get("content") or "")
    source_item_id = str(row.get("source_item_id") or f"fact-check:{row['id']}")
    content_digest = calculate_content_hash(title, content)
    reviewer_hash = str(row.get("content_hash") or content_digest)
    writer_task = writer_task or {}
    rejection = {
        "actor": actor[:200],
        "rejected_at": datetime.now(UTC).isoformat(),
        "authoring_path": authoring_path,
        "writer1_snapshot": "unavailable" if not writer_task else "available",
        **({"authoring_basis": "writer1_snapshot_unavailable"} if not writer_task and authoring_path == "unknown_publication" else {}),
    }
    audit_result = {
        "summary": str(row.get("summary") or ""),
        "reason": str(row.get("reason") or ""),
        "manual_rejection": rejection,
    }
    return {
        "case_key": case_key("fact_auditor", source_item_id, reviewer_hash),
        "source_type": "fact_auditor",
        "auditor_check_id": 0,
        "fact_check_id": int(row["id"]),
        "fact_policy_version": row.get("policy_version"),
        "fact_model": row.get("model"),
        "fact_status": row.get("status"),
        "fact_reason": row.get("reason") or "",
        "fact_summary": row.get("summary") or "",
        "fact_result": _fact_review_brief(_decode(row.get("result_json"), {})),
        "fact_original_text": row.get("original_text") or "",
        "fact_original_url": row.get("original_url") or "",
        "fact_completed_at": row.get("fact_completed_at"),
        "source_item_id": source_item_id,
        "content_hash": reviewer_hash,
        "audit_prompt_version": None,
        "audit_model": row.get("model"),
        "audited_title": title,
        "audited_content": content,
        "audit_result": audit_result,
        "published_at": row.get("published_at"),
        "source_url": writer_task.get("source_url") or row.get("original_url") or row.get("source_url"),
        "source_title": writer_task.get("source_title") or "",
        "source_content": writer_task.get("source_content") or "",
        "task_id": int(writer_task["task_id"]) if writer_task.get("task_id") is not None else None,
        "writer_model": writer_task.get("writer_model"),
        "prompt_template_key": writer_task.get("prompt_template_key"),
        "prompt_version_id": writer_task.get("prompt_version_id"),
        "draft_title": writer_task.get("draft_title"),
        "draft_content": writer_task.get("draft_content"),
        "final_title": writer_task.get("final_title") or title,
        "final_content": writer_task.get("final_content") or content,
    }


def _published_body_signature(value: str) -> str:
    body = normalize_multiline_text(value).strip()
    if body.startswith(ODAILY_PREFIX):
        body = body.removeprefix(ODAILY_PREFIX)
    elif body.startswith("Odaily星球日报讯"):
        body = body.removeprefix("Odaily星球日报讯").lstrip()
    return _normalize_content_spaces(body)


class AITextSelfUpgradeService:
    def __init__(
        self,
        primary_database_path: Path,
        repository: AITextSelfUpgradeRepository,
        ai_client: TextGenerationClient,
        *,
        model: str | None = None,
        fallback_client: TextGenerationClient | None = None,
        fallback_model: str | None = None,
        fallback_reasoning_effort: str | None = None,
        manual_rejection_outbox: Any | None = None,
        prompt_repository: Any | None = None,
    ) -> None:
        self.primary_database_path = primary_database_path
        self.repository = repository
        self.ai_client = ai_client
        self.model = resolve_model(model)
        self.fallback_client = fallback_client
        self.fallback_model = (fallback_model or "").strip() or None
        self.fallback_reasoning_effort = (fallback_reasoning_effort or "").strip() or None
        self.manual_rejection_outbox = manual_rejection_outbox
        self.prompt_repository = prompt_repository
        self._proposal_activation_lock = threading.Lock()

    def run_batch(self, *, run_key: str, since: str | None = None, until: str | None = None) -> dict[str, int]:
        discovered, unlinked = self._discover_cases(since=since, until=until)
        discovered_keys = {str(item["case_key"]) for item in discovered}
        inserted = sum(self.repository.insert_case(item) for item in discovered)
        completed = failed = 0
        attempted: set[str] = set()
        while True:
            case = self.repository.claim_next(
                excluded_case_keys=attempted,
                included_case_keys=discovered_keys if since is not None or until is not None else None,
            )
            if case is None:
                break
            attempted.add(str(case["case_key"]))
            try:
                result, used_model = self._analyze_with_model(case)
                self.repository.complete_analysis(
                    case["case_key"],
                    model=used_model,
                    prompt_version=PROMPT_VERSION,
                    result=result,
                )
                completed += 1
            except Exception as exc:
                self.repository.fail_analysis(case["case_key"], error=f"{type(exc).__name__}: {exc}")
                failed += 1
        self.repository.finish_run(
            run_key,
            status="failed" if failed and completed == 0 else "completed",
            cases_found=inserted,
            cases_completed=completed,
            cases_failed=failed,
            cases_unlinked=unlinked,
        )
        return {"cases_found": inserted, "cases_completed": completed, "cases_failed": failed, "cases_unlinked": unlinked}

    def fail_run(self, run_key: str, error: str) -> None:
        self.repository.finish_run(run_key, status="failed", error=error)

    def analyze_pending_manual_rejections(self, *, limit: int = 10) -> dict[str, int]:
        case_keys = self.repository.pending_manual_rejection_case_keys(limit=limit)
        completed = failed = 0
        for key in case_keys:
            case = self.repository.claim_next(included_case_keys={key})
            if case is None:
                continue
            try:
                result, used_model = self._analyze_with_model(case)
                self.repository.complete_analysis(
                    key,
                    model=used_model,
                    prompt_version=PROMPT_VERSION,
                    result=result,
                )
                completed += 1
            except Exception as exc:
                self.repository.fail_analysis(key, error=f"{type(exc).__name__}: {exc}")
                failed += 1
        return {"analysis_completed": completed, "analysis_failed": failed}

    def _discover_cases(self, *, since: str | None = None, until: str | None = None) -> tuple[list[dict[str, Any]], int]:
        unlinked = 0
        text_since = since or self.repository.enabled_at()
        fact_since = since or self.repository.fact_enabled_at()
        trigger_rows: list[Any] = []
        task_rows: list[Any] = []
        if load_storage_settings().backend == "postgres":
            from packages.common.pg_native import connect_postgres

            source_queries: list[tuple[str, tuple[Any, ...], tuple[str, str]]] = []
            with connect_postgres(schema="main", application_name="odaily-ai-text-upgrade-source") as conn:
                required = conn.execute(
                    """SELECT to_regclass('main.newsflash_production_metadata') AS metadata,
                              to_regclass('main.x_task_pipeline') AS pipeline,
                              to_regclass('main.tasks') AS tasks"""
                ).fetchone()
                if not required or not all(required[key] is not None for key in ("metadata", "pipeline", "tasks")):
                    return [], 0
                tables = {str(row["table_name"]) for row in conn.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema='main'"
                ).fetchall()}
                if "auditor_checks" in tables:
                    query = """SELECT 'text_auditor' AS source_type,a.id AS auditor_check_id,NULL::bigint AS fact_check_id,
                        a.source_item_id,a.content_hash,a.title AS audited_title,a.content AS audited_content,
                        a.source_url AS audit_source_url,a.published_at,a.prompt_version AS audit_prompt_version,
                        a.model AS audit_model,a.audit_result,NULL::text AS policy_version,NULL::text AS fact_status,
                        NULL::text AS fact_reason,NULL::text AS fact_summary,NULL::jsonb AS fact_result,
                        NULL::text AS fact_original_text,NULL::text AS fact_original_url,NULL::timestamptz AS fact_completed_at,
                        COALESCE(a.alerted_at,a.created_at) AS reviewed_at
                    FROM main.auditor_checks a
                    WHERE a.status='flagged' AND COALESCE(a.alerted_at,a.created_at) >= %s::timestamptz
                        AND (%s::timestamptz IS NULL OR COALESCE(a.alerted_at,a.created_at) < %s::timestamptz)
                    ORDER BY COALESCE(a.alerted_at,a.created_at) DESC,a.id DESC"""
                    source_queries.append((query, (text_since, until, until), ("reviewed_at", "auditor_check_id")))
                if {"fact_checks", "fact_check_runs"} <= tables:
                    query = """SELECT 'fact_auditor' AS source_type,0::bigint AS auditor_check_id,f.id AS fact_check_id,
                        f.source_item_id,f.content_hash,f.title AS audited_title,f.content AS audited_content,
                        f.source_url AS audit_source_url,f.published_at,NULL::text AS audit_prompt_version,
                        f.model AS audit_model,NULL::jsonb AS audit_result,f.policy_version,f.status AS fact_status,
                        f.reason AS fact_reason,f.summary AS fact_summary,f.result_json AS fact_result,
                        f.original_text AS fact_original_text,f.original_url AS fact_original_url,
                        r.completed_at AS fact_completed_at,r.completed_at AS reviewed_at
                    FROM main.fact_checks f JOIN LATERAL (
                        SELECT latest.id,latest.status,latest.completed_at FROM main.fact_check_runs latest
                        WHERE latest.check_id=f.id ORDER BY latest.id DESC LIMIT 1
                    ) r ON TRUE
                    WHERE f.status='flagged' AND r.status='flagged' AND r.completed_at >= %s::timestamptz
                        AND (%s::timestamptz IS NULL OR r.completed_at < %s::timestamptz)
                    ORDER BY r.completed_at DESC,r.id DESC"""
                    source_queries.append((query, (fact_since, until, until), ("reviewed_at", "fact_check_id")))
            for query, query_params, key_columns in source_queries:
                trigger_rows.extend(_fetch_postgres_pages(
                    lambda: connect_postgres(schema="main", application_name="odaily-ai-text-upgrade-source"),
                    query, query_params, key_columns=key_columns,
                ))
            if trigger_rows:
                publication_times = [str(row["published_at"]) for row in trigger_rows if row["published_at"]]
                if publication_times:
                    query = """SELECT p.task_id,p.writer_model,p.prompt_template_key,p.prompt_version_id,
                                p.draft_title,p.draft_content,p.final_title,p.final_content,p.write_completed_at,
                                p.publish_completed_at,t.source_url AS task_source_url,t.title AS source_title,
                                t.content AS source_content,m.title AS metadata_title,m.odaily_id,m.id_match_status
                            FROM main.x_task_pipeline p JOIN main.tasks t ON t.id=p.task_id
                            LEFT JOIN main.newsflash_production_metadata m ON m.delivery_key='odaily-task-' || p.task_id::text
                            WHERE p.writer_model IS NOT NULL AND p.write_completed_at IS NOT NULL
                                AND p.publish_completed_at IS NOT NULL
                                AND p.publish_completed_at >= %s::timestamptz - interval '2 days'
                                AND p.publish_completed_at <= %s::timestamptz + interval '2 days'"""
                    task_rows = _fetch_postgres_pages(
                        lambda: connect_postgres(schema="main", application_name="odaily-ai-text-upgrade-source"),
                        query, (min(publication_times), max(publication_times)),
                        key_columns=("publish_completed_at", "task_id"),
                    )
        else:
            if not self.primary_database_path.exists():
                return [], 0
            with connect_sqlite_readonly(self.primary_database_path, timeout_seconds=10) as conn:
                conn.row_factory = sqlite3.Row
                tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                required = {"newsflash_production_metadata", "x_task_pipeline", "tasks"}
                if not required <= tables:
                    return [], 0
                if "auditor_checks" in tables:
                    trigger_rows.extend(conn.execute(
                    """SELECT 'text_auditor' AS source_type,a.id AS auditor_check_id,NULL AS fact_check_id,
                        a.source_item_id,a.content_hash,a.title AS audited_title,a.content AS audited_content,
                        a.source_url AS audit_source_url,a.published_at,a.prompt_version AS audit_prompt_version,
                        a.model AS audit_model,a.audit_result,NULL AS policy_version,NULL AS fact_status,
                        NULL AS fact_reason,NULL AS fact_summary,NULL AS fact_result,
                        NULL AS fact_original_text,NULL AS fact_original_url,NULL AS fact_completed_at,
                        COALESCE(a.alerted_at,a.created_at) AS reviewed_at
                    FROM auditor_checks a
                    WHERE a.status='flagged' AND julianday(COALESCE(a.alerted_at,a.created_at))>=julianday(?)
                        AND (? IS NULL OR julianday(COALESCE(a.alerted_at,a.created_at))<julianday(?))
                    ORDER BY julianday(COALESCE(a.alerted_at,a.created_at)) DESC,a.id DESC""",
                    (text_since, until, until),
                    ).fetchall())
                if {"fact_checks", "fact_check_runs"} <= tables:
                    trigger_rows.extend(conn.execute(
                    """SELECT 'fact_auditor' AS source_type,0 AS auditor_check_id,f.id AS fact_check_id,
                        f.source_item_id,f.content_hash,f.title AS audited_title,f.content AS audited_content,
                        f.source_url AS audit_source_url,f.published_at,NULL AS audit_prompt_version,
                        f.model AS audit_model,NULL AS audit_result,f.policy_version,f.status AS fact_status,
                        f.reason AS fact_reason,f.summary AS fact_summary,f.result_json AS fact_result,
                        f.original_text AS fact_original_text,f.original_url AS fact_original_url,
                        r.completed_at AS fact_completed_at,r.completed_at AS reviewed_at
                    FROM fact_checks f
                    JOIN fact_check_runs r ON r.id=(
                        SELECT latest.id FROM fact_check_runs latest
                        WHERE latest.check_id=f.id ORDER BY latest.id DESC LIMIT 1
                    )
                    WHERE f.status='flagged' AND r.status='flagged' AND julianday(r.completed_at)>=julianday(?)
                        AND (? IS NULL OR julianday(r.completed_at)<julianday(?))
                    ORDER BY julianday(r.completed_at) DESC,r.id DESC""",
                    (fact_since, until, until),
                    ).fetchall())
                if not trigger_rows:
                    return [], 0

                publication_times = [str(row["published_at"]) for row in trigger_rows if row["published_at"]]
                if publication_times:
                    task_rows = conn.execute(
                    """SELECT p.task_id,p.writer_model,p.prompt_template_key,p.prompt_version_id,
                        p.draft_title,p.draft_content,p.final_title,p.final_content,p.write_completed_at,
                        p.publish_completed_at,t.source_url AS task_source_url,t.title AS source_title,
                        t.content AS source_content,m.title AS metadata_title,m.odaily_id,m.id_match_status
                    FROM x_task_pipeline p JOIN tasks t ON t.id=p.task_id
                    LEFT JOIN newsflash_production_metadata m ON m.delivery_key='odaily-task-' || p.task_id
                    WHERE p.writer_model IS NOT NULL AND p.write_completed_at IS NOT NULL
                        AND p.publish_completed_at IS NOT NULL
                        AND julianday(p.publish_completed_at)>=julianday(?) - 2
                        AND julianday(p.publish_completed_at)<=julianday(?) + 2""",
                    (min(publication_times), max(publication_times)),
                    ).fetchall()

        tasks_by_hash: dict[str, list[sqlite3.Row]] = {}
        for task in task_rows:
            digest = calculate_content_hash(task["final_title"], str(task["final_content"] or ""))
            tasks_by_hash.setdefault(digest, []).append(task)

        cases: dict[str, dict[str, Any]] = {}
        for row in trigger_rows:
            audited_title = str(row["audited_title"] or "")
            audited_content = str(row["audited_content"] or "")
            content_digest = calculate_content_hash(audited_title, audited_content)
            reviewer_hash = str(row["content_hash"] or content_digest)
            if (
                row["source_type"] == "text_auditor"
                and row["content_hash"]
                and reviewer_hash != content_digest
            ):
                unlinked += 1
                continue
            matches = tasks_by_hash.get(content_digest, [])
            id_matches = [
                task for task in task_rows
                if task["id_match_status"] == "matched" and str(task["odaily_id"] or "") == str(row["source_item_id"])
            ]
            if len(id_matches) == 1:
                matches = id_matches
            else:
                metadata_matches = [
                    task for task in task_rows
                    if str(task["metadata_title"] or "") == audited_title
                    and str(task["final_title"] or "") == audited_title
                    and _published_body_signature(str(task["final_content"] or ""))
                    == _published_body_signature(audited_content)
                ]
                if len(metadata_matches) == 1:
                    matches = metadata_matches
                else:
                    source_body_matches = [
                        task for task in task_rows
                        if row["audit_source_url"]
                        and str(task["task_source_url"] or "") == str(row["audit_source_url"])
                        and task["metadata_title"]
                        and str(task["metadata_title"]) == str(task["final_title"] or "")
                        and _published_body_signature(str(task["final_content"] or ""))
                        == _published_body_signature(audited_content)
                    ]
                    if len(source_body_matches) == 1:
                        matches = source_body_matches
            if len(matches) != 1:
                unlinked += 1
                continue
            task = matches[0]
            if not task["draft_title"] and not task["draft_content"]:
                unlinked += 1
                continue
            source_type = str(row["source_type"])
            source_item_id = str(row["source_item_id"])
            key = case_key(source_type, source_item_id, reviewer_hash)
            case = {
                "source_type": source_type,
                "case_key": key,
                "auditor_check_id": int(row["auditor_check_id"] or 0),
                "fact_check_id": int(row["fact_check_id"]) if row["fact_check_id"] is not None else None,
                "fact_policy_version": row["policy_version"],
                "fact_model": row["audit_model"] if source_type == "fact_auditor" else None,
                "fact_status": row["fact_status"],
                "fact_reason": row["fact_reason"] or "",
                "fact_summary": row["fact_summary"] or "",
                "fact_result": _fact_review_brief(_decode(row["fact_result"], {})),
                "fact_original_text": row["fact_original_text"] or "",
                "fact_original_url": row["fact_original_url"] or "",
                "fact_completed_at": row["fact_completed_at"],
                "source_item_id": source_item_id,
                "content_hash": reviewer_hash,
                "audit_prompt_version": row["audit_prompt_version"],
                "audit_model": row["audit_model"],
                "audited_title": audited_title,
                "audited_content": audited_content,
                "audit_result": _decode(row["audit_result"], {}),
                "published_at": row["published_at"],
                "source_url": task["task_source_url"] or row["audit_source_url"],
                "source_title": task["source_title"],
                "source_content": str(task["source_content"] or ""),
                "task_id": int(task["task_id"]),
                "writer_model": task["writer_model"],
                "prompt_template_key": task["prompt_template_key"],
                "prompt_version_id": task["prompt_version_id"],
                "draft_title": task["draft_title"],
                "draft_content": task["draft_content"],
                "final_title": task["final_title"],
                "final_content": task["final_content"],
            }
            cases.setdefault(key, case)
        return list(cases.values()), unlinked

    def _generate_text(
        self,
        *,
        prompt: str,
        text_format: dict[str, Any] | None,
        reasoning_effort: str,
    ) -> FallbackTextResult:
        return generate_text_with_fallback(
            self.ai_client,
            primary_model=self.model,
            prompt=prompt,
            text_format=text_format,
            reasoning_effort=reasoning_effort,
            fallback_model=self.fallback_model,
            fallback_reasoning_effort=self.fallback_reasoning_effort,
            fallback_client=self.fallback_client,
        )

    def _analyze_with_model(self, case: dict[str, Any]) -> tuple[dict[str, Any], str]:
        reasoning_effort = "high" if case.get("source_type") == "fact_auditor" else "medium"
        generation = self._generate_text(
            prompt=build_prompt(case),
            text_format=OUTPUT_SCHEMA,
            reasoning_effort=reasoning_effort,
        )
        return parse_output(generation.raw_output, case), generation.model

    def _analyze(self, case: dict[str, Any]) -> dict[str, Any]:
        return self._analyze_with_model(case)[0]

    def run_prompt_proposals_due(self, *, now: datetime | None = None) -> dict[str, int] | None:
        local_now = now or datetime.now(UTC)
        if local_now.tzinfo is None:
            local_now = local_now.replace(tzinfo=UTC)
        if not is_offpeak_window(local_now):
            return None
        schedule = self.repository.prompt_proposal_schedule()
        scheduled_at = _parse_datetime(schedule["next_at"])
        if local_now.astimezone(UTC) < scheduled_at.astimezone(UTC):
            return None
        run_key = "prompt-proposals:" + scheduled_at.astimezone(UTC).isoformat(timespec="seconds")
        stamp = local_now.astimezone(UTC).isoformat()
        if not self.repository.start_prompt_proposal_run(run_key, now=stamp):
            return None
        try:
            cases = self.repository.prompt_proposal_cases(
                since=schedule["enabled_at"], limit=PROMPT_PROPOSAL_CASE_BATCH_SIZE,
            )
            prepared, case_targets = self._proposal_inputs(cases)
            proposals: list[dict[str, Any]] = []
            if prepared:
                targets = sorted({target for values in case_targets.values() for target in values})
                prompts = {target: self._active_prompt_for_target(target)[0] for target in targets}
                generation = self._generate_text(
                    prompt=build_proposal_prompt(prepared, prompts),
                    text_format=PROPOSAL_SCHEMA,
                    reasoning_effort="high",
                )
                proposals = self._validate_proposals(
                    parse_proposals(generation.raw_output),
                    case_targets=case_targets,
                    prompts=prompts,
                    source_cases=cases,
                )
            next_at = next_offpeak_proposal_at(local_now)
            case_keys = [str(case["case_key"]) for case in cases]
            self.repository.complete_prompt_proposal_run(
                run_key, case_keys=case_keys, proposals=proposals, next_at=next_at.isoformat(),
            )
            result = {"proposal_cases": len(cases), "prompt_proposals": len(proposals)}
        except Exception as exc:
            retry_after = (local_now.astimezone(UTC) + timedelta(minutes=5)).isoformat()
            self.repository.fail_prompt_proposal_run(
                run_key, error=f"{type(exc).__name__}: {exc}", retry_after=retry_after,
            )
            return {"proposal_failed": 1}
        # Activate newly locked proposals outside the run-failure handler so a
        # transient activation error never rewrites a completed run as failed;
        # the worker's periodic recovery retries any remaining 'approved' rows.
        if proposals:
            result.update(self.recover_approved_prompt_proposals(limit=max(20, len(proposals))))
        return result

    def _proposal_inputs(
        self, cases: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], dict[str, set[str]]]:
        prepared: list[dict[str, Any]] = []
        targets_by_case: dict[str, set[str]] = {}
        for case in cases:
            targets = _upgrade_targets(case)
            if not targets:
                continue
            case_key_value = str(case["case_key"])
            targets_by_case[case_key_value] = targets
            audit_result = case.get("audit_result") if isinstance(case.get("audit_result"), dict) else {}
            fact_result = case.get("fact_result") if isinstance(case.get("fact_result"), dict) else {}
            prepared.append({
                "case_key": case_key_value,
                "source_type": case.get("source_type"),
                "manual_vs_ai": bool(audit_result.get("manual_rejection")),
                "verdict": _canonical_verdict(case),
                "allowed_targets": sorted(targets),
                "prompt_template_key": case.get("prompt_template_key"),
                "published_title": _clip(case.get("audited_title"), 300),
                "published_text": _clip(case.get("audited_content"), 1800),
                "writer_draft": _clip(case.get("draft_title"), 200) + "\n" + _clip(case.get("draft_content"), 1200),
                "reviewer_opinion": _clip(case.get("fact_summary") or case.get("fact_reason") or audit_result.get("summary"), 900),
                "reviewer_details": _clip(_json_for_prompt(case.get("fact_result") if case.get("source_type") == "fact_auditor" else audit_result), 1800),
                "faust_rationale": _clip(case.get("rationale"), 1200),
                "faust_evidence": [
                    {
                        "location": _clip(item.get("location"), 80),
                        "quote": _clip(item.get("quote"), 300),
                        "explanation": _clip(item.get("explanation"), 400),
                    }
                    for item in (case.get("evidence") or [])[:3]
                    if isinstance(item, dict)
                ],
            })
        return prepared, targets_by_case

    def _active_prompt_for_target(self, target: str) -> tuple[str, str]:
        if target.startswith("writer1:"):
            prompt = self._writer_prompt_repository().get_active_prompt(target.partition(":")[2])
            return prompt.content, str(prompt.id)
        default = _default_auditor_prompt(target)
        return self.repository.get_or_seed_prompt_override(target, default)

    def _writer_prompt_repository(self):
        if self.prompt_repository is None:
            from packages.x_processing.repository import create_x_processing_repository

            self.prompt_repository = create_x_processing_repository()
        return self.prompt_repository

    def _validate_proposals(
        self,
        candidates: list[dict[str, Any]],
        *,
        case_targets: dict[str, set[str]],
        prompts: dict[str, str],
        source_cases: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        prepared: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        seen_targets: set[str] = set()
        case_by_key = {str(case["case_key"]): case for case in source_cases}
        for candidate in candidates:
            target = candidate["target_prompt"]
            if target not in prompts:
                raise ValueError("提案目标不在当前可升级 Prompt 范围内")
            case_keys = candidate["case_keys"]
            if any(key not in case_targets or target not in case_targets[key] for key in case_keys):
                raise ValueError("提案引用了不能支持该 Prompt 目标的案例")
            before = prompts[target]
            after = apply_patch(
                before, operation=candidate["operation"], anchor=candidate["anchor"],
                replacement=candidate["replacement"],
            )
            if after == before:
                continue
            signature = (target, after)
            if signature in seen:
                raise ValueError("同一目标 Prompt 的重复规则应合并为一条提案并列出全部来源案例")
            if target in seen_targets:
                raise ValueError("同一轮归纳中，一个目标 Prompt 只能有一条合并后的提案")
            seen.add(signature)
            seen_targets.add(target)
            case_summaries = [{
                "case_key": key,
                "source_item_id": case.get("source_item_id"),
                "title": _clip(case.get("audited_title"), 300),
                "source_type": case.get("source_type"),
                "verdict": _canonical_verdict(case),
                "published_at": case.get("published_at"),
                "reviewer_summary": _clip(
                    case.get("fact_summary") or case.get("fact_reason")
                    or _object(case.get("audit_result")).get("summary"), 600,
                ),
                "faust_rationale": _clip(case.get("rationale"), 1000),
                "faust_evidence": [
                    {
                        "location": _clip(item.get("location"), 80),
                        "quote": _clip(item.get("quote"), 300),
                        "explanation": _clip(item.get("explanation"), 400),
                    }
                    for item in (case.get("evidence") or [])[:2]
                    if isinstance(item, dict)
                ],
            } for key in case_keys if (case := case_by_key.get(key)) is not None]
            content, base_version = self._active_prompt_for_target(target)
            if content != before:
                raise RuntimeError("归纳期间目标 Prompt 已变化，请在下次归纳时重试")
            base_hash = hashlib.sha256(before.encode("utf-8")).hexdigest()
            proposal_key = hashlib.sha256(
                f"{target}\n{candidate['operation']}\n{candidate['anchor']}\n{candidate['replacement']}\n{','.join(case_keys)}".encode("utf-8")
            ).hexdigest()
            prepared.append({
                **candidate,
                "proposal_key": proposal_key,
                "before_prompt": before,
                "after_prompt": after,
                "base_version": base_version,
                "base_content_sha256": base_hash,
                "case_summaries": case_summaries,
            })
        return prepared

    def decide_prompt_proposal(
        self, proposal_id: int, *, decision: str, actor: str, note: str = "",
    ) -> dict[str, Any]:
        with self._proposal_activation_lock:
            proposal = self.repository.decide_prompt_proposal(
                proposal_id, decision=decision, actor=actor, note=note,
            )
            if decision == "reject":
                return proposal
            return self._activate_approved_prompt_proposal(proposal)

    def recover_approved_prompt_proposals(self, *, limit: int = 20) -> dict[str, int]:
        with self._proposal_activation_lock:
            activated = stale = failed = 0
            for proposal in self.repository.approved_prompt_proposals(limit=limit):
                try:
                    result = self._activate_approved_prompt_proposal(proposal)
                    activated += int(result.get("status") == "activated")
                except ValueError:
                    stale += 1
                except Exception:
                    failed += 1
            return {
                "prompt_proposals_recovered": activated,
                "prompt_proposals_stale": stale,
                "prompt_proposals_recovery_failed": failed,
            }

    def _activate_approved_prompt_proposal(self, proposal: dict[str, Any]) -> dict[str, Any]:
        proposal_id = int(proposal["id"])
        target = str(proposal["target_prompt"])
        actor = str(proposal.get("reviewed_by") or "")
        try:
            current_content, current_version = self._active_prompt_for_target(target)
            if current_version == proposal["base_version"] and hashlib.sha256(current_content.encode("utf-8")).hexdigest() == proposal["base_content_sha256"]:
                if target.startswith("writer1:"):
                    active = self._writer_prompt_repository().replace_prompt_version(
                        template_key=target.partition(":")[2], expected_version_id=int(current_version),
                        expected_content_sha256=proposal["base_content_sha256"], content=proposal["after_prompt"],
                        note=f"Faust proposal {proposal['proposal_key']}",
                    )
                    activated_version = str(active.id)
                else:
                    activated_version = self.repository.activate_prompt_override(
                        target, expected_version=current_version,
                        expected_sha256=proposal["base_content_sha256"], content=proposal["after_prompt"],
                        actor=actor, proposal_key=proposal["proposal_key"],
                    )
            elif current_content == proposal["after_prompt"] and target.startswith("writer1:"):
                active = self._writer_prompt_repository().get_active_prompt(target.partition(":")[2])
                if active.note != f"Faust proposal {proposal['proposal_key']}":
                    raise RuntimeError("目标 Prompt 已被其他改动替换")
                activated_version = str(active.id)
            elif current_content == proposal["after_prompt"]:
                activated_version = current_version
            else:
                self.repository.set_prompt_proposal_status(proposal_id, status="stale", error="目标 Prompt 已变化，请重新生成提案")
                raise ValueError("目标 Prompt 已变化，本提案已标记过期")
        except ValueError as exc:
            current = self.repository.prompt_proposal_detail(proposal_id)
            if current.get("status") == "approved":
                self.repository.set_prompt_proposal_status(proposal_id, status="stale", error=str(exc))
            raise
        except RuntimeError as exc:
            message = str(exc)
            if "Prompt 已变化" in message or "Prompt 当前版本" in message:
                self.repository.set_prompt_proposal_status(proposal_id, status="stale", error=message)
                raise ValueError("目标 Prompt 已变化，本提案已标记过期") from exc
            self.repository.set_prompt_proposal_status(proposal_id, status="failed", error=f"{type(exc).__name__}: {exc}")
            raise
        except Exception as exc:
            self.repository.set_prompt_proposal_status(proposal_id, status="failed", error=f"{type(exc).__name__}: {exc}")
            raise
        # If this write fails after the Prompt became active, keep the proposal
        # approved so the worker can safely retry the idempotent activation.
        self.repository.set_prompt_proposal_status(proposal_id, status="activated", activated_version=activated_version)
        return self.repository.prompt_proposal_detail(proposal_id)


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _canonical_verdict(case: dict[str, Any]) -> str:
    verdict = str(case.get("verdict") or "")
    return "auditor_false_positive" if verdict == "fact_auditor_error" else verdict


def _upgrade_targets(case: dict[str, Any]) -> set[str]:
    audit_result = case.get("audit_result") if isinstance(case.get("audit_result"), dict) else {}
    manual_rejection = bool(audit_result.get("manual_rejection"))
    verdict = _canonical_verdict(case)
    source_type = str(case.get("source_type") or "")
    if verdict == "auditor_false_positive":
        if source_type == "text_auditor":
            return {"auditor.text"}
        if source_type == "fact_auditor":
            fact_result = case.get("fact_result") if isinstance(case.get("fact_result"), dict) else {}
            stages = fact_result.get("stages") if isinstance(fact_result.get("stages"), dict) else {}
            targets: set[str] = set()
            comparison_stage = stages.get("comparison") if isinstance(stages.get("comparison"), dict) else {}
            comparison = comparison_stage.get("result") if isinstance(comparison_stage.get("result"), dict) else {}
            if comparison.get("status") in {"flagged", "source_mismatch"} or comparison.get("issues"):
                targets.add("fact_auditor.comparison")
            external_stage = stages.get("external") if isinstance(stages.get("external"), dict) else {}
            external = external_stage.get("result") if isinstance(external_stage.get("result"), dict) else {}
            findings = external.get("findings") if isinstance(external.get("findings"), list) else []
            if any(isinstance(item, dict) and item.get("verdict") == "contradicted" for item in findings):
                targets.add("fact_auditor.search")
            return targets
    if verdict == "writer1_error" and not manual_rejection:
        template_key = str(case.get("prompt_template_key") or "").strip()
        if template_key:
            return {f"writer1:{template_key}"}
    return set()


def _default_auditor_prompt(target: str) -> str:
    if target == "auditor.text":
        from packages.auditor.prompts import AUDITOR_INSTRUCTIONS

        return AUDITOR_INSTRUCTIONS
    from packages.fact_auditor.prompts import comparison_prompt, screening_prompt, search_prompt

    defaults = {
        "fact_auditor.screening": screening_prompt("", "", _resolve_active=False).partition("\n待审快讯：")[0],
        "fact_auditor.comparison": comparison_prompt("", "", "", _resolve_active=False).partition("\n材料：")[0],
        "fact_auditor.search": search_prompt("", "", [], "", _resolve_active=False).partition("\n材料：")[0],
    }
    try:
        return defaults[target]
    except KeyError as exc:
        raise ValueError("不支持的审核者 Prompt 目标") from exc


def _clip(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _json_for_prompt(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
