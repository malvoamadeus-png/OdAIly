from __future__ import annotations

import json
import os
import random
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from packages.common.config import ExternalMediaAlertSettings
from packages.common.heartbeat import HeartbeatThrottle
from packages.common.paths import get_paths
from packages.editor_plugin_feed_writer import LocalEditorPluginFeedWriter
from packages.x_processing.ai_client import OpenAIResponsesClient, TextGenerationClient
from packages.x_processing.models import PromptTemplateVersion, render_prompt_content
from packages.x_processing.searcher import (
    CachedEmbeddingService,
    DashScopeEmbeddingClient,
    SearchCache,
    SearchDecision,
    SearchDocument,
    top_match,
)
from packages.x_processing.odaily_reference_source import fetch_odaily_reference_documents_from_api
from packages.x_processing.telegram import TelegramClient, skipped_telegram_result

from .models import (
    ALERT_PROMPT_KEY,
    AI_SOURCE_ALERT_TASK_SOURCE,
    ALERT_TASK_SOURCE,
    AlertStage,
    BLOOMBERG_PROMPT_KEY,
    DomainDiscardReason,
    DomainJudgeRoute,
    MAINSTREAM_MEDIA_TASK_SOURCE,
    StageRunResult,
)
from .repository import ExternalMediaAlertRepository, utc_now


class HandledStageError(RuntimeError):
    pass


DOMAIN_JSON_SCHEMA = {
    "type": "json_schema",
    "name": "external_media_alert_domain_judge",
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "route": {
                "type": "string",
                "enum": ["crypto", "discard"],
            },
            "discard_reason": {
                "type": "string",
                "enum": ["none", "non_crypto", "market_analysis"],
            },
        },
        "required": ["route", "discard_reason"],
    },
    "strict": True,
}

BLOOMBERG_DOMAIN_JSON_SCHEMA = {
    "type": "json_schema",
    "name": "bloomberg_alert_domain_judge",
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "route": {"type": "string", "enum": ["eligible", "discard"]},
            "categories": {
                "type": "array",
                "items": {"type": "string", "enum": ["crypto", "trump", "ai"]},
            },
        },
        "required": ["route", "categories"],
    },
    "strict": True,
}

BLOOMBERG_CATEGORY_ORDER = ("crypto", "trump", "ai")


ALERT_AI_REVIEW_SCHEMA = {
    "type": "json_schema",
    "name": "external_media_alert_search_review",
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "is_duplicate": {"type": "boolean"},
            "duplicate_target_type": {
                "type": "string",
                "enum": ["odaily_published", "external_media_alert_history", "none"],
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


class ExternalMediaAlertWorker:
    def __init__(
        self,
        *,
        stage: AlertStage,
        repository: ExternalMediaAlertRepository,
        settings: ExternalMediaAlertSettings,
        ai_client: TextGenerationClient | None = None,
        search_embedding_service: CachedEmbeddingService | None = None,
        search_ai_client: TextGenerationClient | None = None,
        telegram_client: TelegramClient | None = None,
        worker_id: str | None = None,
        idle_sleep_seconds: float = 5.0,
    ) -> None:
        self.stage = stage
        self.repository = repository
        self.settings = settings
        self.worker_id = worker_id or f"{stage}-{os.getpid()}-{uuid4().hex[:8]}"
        self.idle_sleep_seconds = idle_sleep_seconds
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._prompt_cache: dict[str, Any] = {}
        self._search_cache_store = SearchCache(_search_cache_path_for_repository(self.repository))
        self.feed_writer = LocalEditorPluginFeedWriter()

        self.ai_client = (ai_client or self._build_ai_client()) if stage in {"domain_judge", "search"} else ai_client
        self.search_embedding_service = search_embedding_service or (self._build_embedding_service() if stage == "search" else None)
        self.search_ai_client = search_ai_client or (self.ai_client if stage == "search" else None)
        self.telegram_client = telegram_client or TelegramClient(
            bot_token=settings.telegram_bot_token,
            chat_id=settings.telegram_chat_id,
            message_thread_id=settings.telegram_message_thread_id,
            timeout_seconds=settings.telegram_timeout_seconds,
            max_attempts=settings.retry.max_attempts,
            backoff_seconds=settings.retry.backoff_seconds,
        )
        self._heartbeat = HeartbeatThrottle(
            component=f"external_media_alert_{self.stage}",
            worker_id=self.worker_id,
            writer=lambda component, worker_id, status, success, error, metadata: self.repository.record_worker_heartbeat(
                component=component,
                worker_id=worker_id,
                status=status,
                success=success,
                error=error,
                metadata=metadata,
            ),
        )

    def _build_ai_client(self) -> TextGenerationClient:
        if not self.settings.openai_api_key:
            raise RuntimeError("Missing OPENAI_API_KEY")
        return OpenAIResponsesClient(
            api_key=self.settings.openai_api_key,
            base_url=str(self.settings.openai_base_url),
            api_style=self.settings.openai_api_style,
            timeout_seconds=self.settings.request_timeout_seconds,
            max_attempts=self.settings.retry.max_attempts,
            backoff_seconds=self.settings.retry.backoff_seconds,
        )

    def _build_embedding_service(self) -> CachedEmbeddingService:
        if not self.settings.dashscope_api_key:
            raise RuntimeError("Missing DASHSCOPE_API_KEY")
        client = DashScopeEmbeddingClient(
            api_key=self.settings.dashscope_api_key,
            base_url=str(self.settings.search_embedding_base_url),
            model=self.settings.search_embedding_model,
            timeout_seconds=self.settings.request_timeout_seconds,
            max_attempts=self.settings.retry.max_attempts,
            backoff_seconds=self.settings.retry.backoff_seconds,
        )
        return CachedEmbeddingService(client=client, cache=self._search_cache_store)

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()

    def run_once(self) -> StageRunResult:
        task = None
        try:
            task = self.repository.claim_task(self.stage, worker_id=self.worker_id)
            if task is None:
                result = StageRunResult(0, self.stage, 0, 0, "no task")
                self._record_heartbeat(result)
                return result
            result = self.process_claimed_task(task)
        except HandledStageError as exc:
            task_label = str(task.id) if task is not None else "unknown"
            result = StageRunResult(1, self.stage, 0, 1, f"failed task {task_label}: {exc}")
        except Exception as exc:
            if task is not None:
                self.repository.fail_task(task.id, stage=self.stage, error=str(exc))
                result = StageRunResult(1, self.stage, 0, 1, f"failed task {task.id}: {exc}")
            else:
                result = StageRunResult(1, self.stage, 0, 1, f"worker failed before claim: {exc}")
        self._record_heartbeat(result)
        return result

    def process_claimed_task(self, task) -> StageRunResult:
        """Execute a task claimed by the shared local pipeline queue owner."""
        try:
            set_claim = getattr(self.repository, "set_claim_context", None)
            if callable(set_claim):
                set_claim(task)
            self._process_task(task)
            return StageRunResult(0, self.stage, 1, 0, f"processed task {task.id}")
        except Exception as exc:
            owns_claim = getattr(self.repository, "owns_task_claim", lambda _task: True)(task)
            if owns_claim:
                try:
                    self.repository.fail_task(task.id, stage=self.stage, error=str(exc))
                except RuntimeError:
                    pass
            return StageRunResult(1, self.stage, 0, 1, f"failed task {task.id}: {exc}")

    def run_forever(self) -> None:
        notify_thread = self._start_notify_listener()
        print(f"[odaily] external media alert worker started. stage={self.stage} worker_id={self.worker_id}")
        try:
            while not self._stop_event.is_set():
                result = self.run_once()
                if result.processed or result.failed:
                    print(f"[odaily] external media alert stage={self.stage} {result.message}")
                    if result.processed:
                        continue
                self._wake_event.wait(self.idle_sleep_seconds + random.uniform(0, 0.5))
                self._wake_event.clear()
        finally:
            self.stop()
            if notify_thread:
                notify_thread.join(timeout=2)

    def _record_heartbeat(self, result: StageRunResult) -> None:
        if not hasattr(self.repository, "record_worker_heartbeat"):
            return
        try:
            self._heartbeat.send(
                status="ok" if not result.failed else "failed",
                success=not bool(result.failed),
                error=result.message if result.failed else None,
                metadata={
                    "stage": self.stage,
                    "processed": result.processed,
                    "failed": result.failed,
                    "message": result.message,
                },
            )
        except Exception as exc:
            print(f"[odaily] external media alert heartbeat failed stage={self.stage}: {exc}")

    def _process_task(self, task) -> None:
        if self.stage == "domain_judge":
            self._run_domain_judge(task)
            return
        if self.stage == "search":
            self._run_search(task)
            return
        if self.stage == "notify":
            self._run_notify(task)
            return
        raise ValueError(f"unknown stage: {self.stage}")

    def _run_domain_judge(self, task) -> None:
        if task.metadata.get("site_key") == "bloomberg_news":
            self._run_bloomberg_domain_judge(task)
            return
        prompt = self._get_prompt(ALERT_PROMPT_KEY)
        from packages.local_classifier import (
            build_local_raw_output,
            decide_alert_domain,
            get_mode,
            predict_remote,
        )

        mode = get_mode("ODAILY_LOCAL_ALERT_MODE")
        model_name = self.settings.domain_judge_model
        raw_output: str | None = None
        route: DomainJudgeRoute | None = None
        discard_reason: DomainDiscardReason | None = None
        if mode != "off":
            prediction = predict_remote("alert_domain", self._local_classifier_record(task))
            if prediction is not None:
                local_decision = decide_alert_domain(prediction, mode=mode)
                if local_decision is not None:
                    route, discard_reason = local_decision  # type: ignore[assignment]
                    raw_output = build_local_raw_output(
                        prediction=prediction,
                        mode=mode,
                        payload={"route": route, "discard_reason": discard_reason},
                    )
                    model_name = f"local-kd:{prediction.get('model_version')}:alert_domain"
        if raw_output is None or route is None or discard_reason is None:
            raw_output = self.ai_client.generate_text(
                model=self.settings.domain_judge_model,
                prompt=build_domain_prompt(task=task, prompt=prompt),
                text_format=DOMAIN_JSON_SCHEMA,
                reasoning_effort="none",
            )
            route, discard_reason = parse_domain_route(raw_output)
        if route == "discard":
            self.repository.complete_domain_discard(
                task.id,
                prompt=prompt,
                model=model_name,
                raw_output=raw_output,
                discard_reason=discard_reason,
            )
            return
        self.repository.complete_domain(
            task.id,
            route="crypto",
            prompt=prompt,
            model=model_name,
            raw_output=raw_output,
        )

    def _run_bloomberg_domain_judge(self, task) -> None:
        prompt = self._get_prompt(BLOOMBERG_PROMPT_KEY)
        from packages.local_classifier import (
            build_local_raw_output,
            decide_alert_bloomberg,
            get_mode,
            predict_remote,
        )

        mode = get_mode("ODAILY_LOCAL_ALERT_MODE")
        model_name = self.settings.domain_judge_model
        raw_output: str | None = None
        eligible: bool | None = None
        categories: tuple[str, ...] = ()
        if mode != "off":
            prediction = predict_remote("alert_bloomberg", self._local_classifier_record(task))
            if prediction is not None:
                local_decision = decide_alert_bloomberg(prediction, mode=mode)
                if local_decision is not None:
                    eligible, categories = local_decision
                    raw_output = build_local_raw_output(
                        prediction=prediction,
                        mode=mode,
                        payload={
                            "route": "eligible" if eligible else "discard",
                            "categories": list(categories),
                        },
                    )
                    model_name = f"local-kd:{prediction.get('model_version')}:alert_bloomberg"
        if raw_output is None or eligible is None:
            raw_output = self.ai_client.generate_text(
                model=self.settings.domain_judge_model,
                prompt=build_bloomberg_domain_prompt(task=task, prompt=prompt),
                text_format=BLOOMBERG_DOMAIN_JSON_SCHEMA,
                reasoning_effort="none",
            )
            eligible, categories = parse_bloomberg_domain_result(raw_output)
        if not eligible:
            self.repository.complete_domain_discard(
                task.id,
                prompt=prompt,
                model=model_name,
                raw_output=raw_output,
                discard_reason="outside_watchlist",
            )
            return
        self.repository.complete_domain(
            task.id,
            route="bloomberg",
            categories=categories,
            prompt=prompt,
            model=model_name,
            raw_output=raw_output,
        )

    @staticmethod
    def _local_classifier_record(task) -> dict[str, Any]:
        return {
            "source": task.source,
            "source_url": task.source_url or "",
            "title": task.title or "",
            "content": str(task.metadata.get("excerpt") or task.content or "")[:1500],
            "site_display_name": str(task.metadata.get("site_display_name") or ""),
            "site_key": str(task.metadata.get("site_key") or ""),
        }

    def _run_search(self, task) -> None:
        if self.search_embedding_service is None:
            raise RuntimeError("search embedding service is not configured")
        excerpt = str(task.metadata.get("excerpt") or task.content or "").strip()
        query = SearchDocument(
            doc_type="external_media_alert",
            doc_id=task.source_item_id,
            title=task.title,
            content=excerpt or (task.title or ""),
            source=task.source,
            source_url=task.source_url,
            task_id=task.id,
            published_at=task.published_at,
            metadata=task.metadata,
        )
        cache = getattr(self.search_embedding_service, "cache", None)
        if cache is not None and hasattr(cache, "upsert_document"):
            cache.upsert_document(query)
        recent_since = utc_since_hours(self.settings.search_window_hours)
        odaily_documents = self._load_odaily_reference_documents(since=recent_since)
        history_documents_all = self._load_history_documents(since=None)
        exact = exact_duplicate_decision(query=query, documents=odaily_documents, target_type="odaily_published")
        if exact is None:
            exact = exact_duplicate_decision(
                query=query,
                documents=history_documents_all,
                target_type="external_media_alert_history",
            )
        if exact is not None:
            self.repository.complete_search_duplicate(task.id, result=exact.to_result())
            return

        history_documents_recent = self._load_history_documents(since=recent_since)
        query_vector = self.search_embedding_service.embed_one(
            cache_key=f"external_media_alert_task:{task.id}",
            text=query.embedding_text,
        )
        match = top_match(
            query_vector,
            self.search_embedding_service.embed_documents(odaily_documents + history_documents_recent),
        )
        decision = self._semantic_duplicate_decision(query=query, match=match)
        if decision is not None and decision.is_duplicate:
            self.repository.complete_search_duplicate(task.id, result=decision.to_result())
            return
        self.repository.complete_search_ready(
            task.id,
            result={
                "is_duplicate": False,
                "duplicate_target_type": "none",
                "duplicate_target_id": None,
                "reason": "no_match",
            },
        )

    def _semantic_duplicate_decision(self, *, query: SearchDocument, match) -> SearchDecision | None:
        if match is None:
            return None
        target_type = "odaily_published" if match.document.source == "odaily" else "external_media_alert_history"
        if match.similarity >= self.settings.search_duplicate_threshold:
            return SearchDecision(
                is_duplicate=True,
                duplicate_target_type=target_type,
                duplicate_target_id=match.document.doc_id,
                reason="same_event",
                similarity=match.similarity,
            )
        if match.similarity < self.settings.search_ai_review_threshold or self.search_ai_client is None:
            return None
        raw_output = self.search_ai_client.generate_text(
            model=self.settings.domain_judge_model,
            prompt=build_alert_ai_review_prompt(query=query, match=match, target_type=target_type),
            text_format=ALERT_AI_REVIEW_SCHEMA,
        )
        payload = parse_alert_ai_review_output(raw_output)
        is_duplicate = bool(payload.get("is_duplicate"))
        duplicate_target_type = str(payload.get("duplicate_target_type") or "none")
        duplicate_target_id = str(payload.get("duplicate_target_id") or match.document.doc_id)
        return SearchDecision(
            is_duplicate=is_duplicate,
            duplicate_target_type=duplicate_target_type if is_duplicate else "none",
            duplicate_target_id=duplicate_target_id if is_duplicate else None,
            reason=str(payload.get("reason") or "unrelated"),
            similarity=match.similarity,
            raw_ai_output=raw_output,
        )

    def _run_notify(self, task) -> None:
        result = skipped_telegram_result("business alert notice disabled; use editor plugin feed")
        self.repository.complete_notify(task.id, telegram_result=result.model_dump(mode="json"))
        self._write_external_alert_feed(task)
        cache = self._search_cache()
        if cache is not None:
            now = datetime.now(UTC)
            cache.upsert_document(
                SearchDocument(
                    doc_type="external_media_alert_history",
                    doc_id=task.source_item_id,
                    title=task.title,
                    content=task.content,
                    source=task.source,
                    source_url=task.source_url,
                    task_id=task.id,
                    published_at=task.published_at,
                    status="notified",
                    created_at=task.created_at or now,
                    updated_at=now,
                    metadata=task.metadata,
                )
            )

    def _get_prompt(self, template_key: str):
        prompt = self._prompt_cache.get(template_key)
        if prompt is None:
            prompt = self.repository.get_active_prompt(template_key)
            self._prompt_cache[template_key] = prompt
        return prompt

    def _write_external_alert_feed(self, task) -> None:
        try:
            metadata = task.metadata
            if metadata.get("site_key") == "bloomberg_news":
                pipeline = self.repository.get_pipeline(task.id)
                categories = pipeline.domain_output.get("categories", [])
                metadata = {**metadata, "bloomberg_categories": categories}
            self.feed_writer.upsert_external_media_alert(
                task_id=task.id,
                source=task.source,
                source_url=task.source_url,
                title=task.title,
                content=task.content,
                metadata=metadata,
                occurred_at=datetime.now(UTC),
            )
        except Exception as exc:
            print(f"[odaily] local feed write skipped external_alert_task_id={task.id} error={exc}")

    def _start_notify_listener(self) -> threading.Thread | None:
        return None

    def _listen_for_changes(self) -> None:
        return None

    def _load_odaily_reference_documents(self, *, since: datetime) -> list[SearchDocument]:
        cache = self._search_cache()
        try:
            api_documents = fetch_odaily_reference_documents_from_api(
                since=since,
                timeout_seconds=self.settings.request_timeout_seconds,
            )
            if cache is not None:
                cache.upsert_documents(api_documents)
            return api_documents
        except Exception as exc:
            print(f"[odaily] external alert odaily api refresh failed; fallback=local-sqlite-cache error={exc}")
        if cache is None:
            return self.repository.list_odaily_reference_documents(since=since)
        local_documents = cache.list_odaily_reference_documents(since=since)
        if local_documents:
            return local_documents
        remote_documents = self.repository.list_odaily_reference_documents(since=since)
        cache.upsert_documents(remote_documents)
        return remote_documents

    def _load_history_documents(self, *, since: datetime | None) -> list[SearchDocument]:
        cache = self._search_cache()
        if cache is None:
            return self.repository.list_notified_alert_documents(since=since)
        local_documents = cache.list_notified_alert_documents(since=since)
        if local_documents:
            return local_documents
        remote_documents = self.repository.list_notified_alert_documents(since=since)
        cache.upsert_documents(remote_documents)
        return remote_documents

    def _search_cache(self) -> SearchCache | None:
        return self._search_cache_store


def utc_since_hours(hours: int) -> datetime:
    return datetime.now(UTC) - timedelta(hours=hours)


def build_domain_prompt(*, task, prompt: PromptTemplateVersion) -> str:
    excerpt = str(task.metadata.get("excerpt") or task.content or "").strip()
    source_kind = alert_source_kind_label(task)
    return (
        f"{render_prompt_content(prompt)}\n\n"
        f"【待判断内容】\n"
        f"任务类型：{source_kind}\n"
        f"来源媒体：{task.metadata.get('site_display_name') or alert_source_label(task)}\n"
        f"站点标识：{task.metadata.get('site_key') or ''}\n"
        f"标题：{task.title or ''}\n"
        f"内容摘要：{excerpt}\n"
        f"原链接：{task.source_url or ''}\n"
    )


def build_bloomberg_domain_prompt(*, task, prompt: PromptTemplateVersion) -> str:
    excerpt = str(task.metadata.get("excerpt") or task.content or "").strip()
    return (
        f"{render_prompt_content(prompt)}\n\n"
        "【待判断内容】\n"
        "任务类型：Bloomberg 标题提醒\n"
        f"来源媒体：{task.metadata.get('site_display_name') or 'Bloomberg'}\n"
        f"标题：{task.title or ''}\n"
        f"RSS 摘要：{excerpt}\n"
        f"原链接：{task.source_url or ''}\n"
    )


def parse_bloomberg_domain_result(value: str) -> tuple[bool, tuple[str, ...]]:
    payload = json.loads(strip_code_fence(value))
    if not isinstance(payload, dict):
        raise ValueError("Bloomberg domain judge output must be a JSON object")
    route = payload.get("route")
    raw_categories = payload.get("categories")
    if route not in {"eligible", "discard"}:
        raise ValueError(f"invalid Bloomberg domain route: {route}")
    if not isinstance(raw_categories, list):
        raise ValueError("Bloomberg domain categories must be an array")
    if any(category not in BLOOMBERG_CATEGORY_ORDER for category in raw_categories):
        raise ValueError("invalid Bloomberg domain category")
    categories = tuple(category for category in BLOOMBERG_CATEGORY_ORDER if category in raw_categories)
    if route == "eligible" and not categories:
        raise ValueError("eligible Bloomberg item must have at least one category")
    if route == "discard" and categories:
        raise ValueError("discarded Bloomberg item must not have categories")
    return route == "eligible", categories


def parse_domain_route(value: str) -> tuple[DomainJudgeRoute, DomainDiscardReason]:
    text = strip_code_fence(value)
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("domain judge output must be a JSON object")
    route = payload.get("route")
    if route not in {"crypto", "discard"}:
        raise ValueError(f"invalid domain route: {route}")
    discard_reason = payload.get("discard_reason")
    if route == "discard":
        if discard_reason in {None, ""}:
            discard_reason = "non_crypto"
        if discard_reason not in {"non_crypto", "market_analysis"}:
            raise ValueError(f"invalid discard_reason: {discard_reason}")
    else:
        if discard_reason in {None, ""}:
            discard_reason = "none"
        if discard_reason != "none":
            raise ValueError("crypto route requires discard_reason none")
    if route == "discard" and discard_reason == "none":
        raise ValueError("discard route requires a discard_reason")
    return route, discard_reason


def exact_duplicate_decision(
    *,
    query: SearchDocument,
    documents: list[SearchDocument],
    target_type: str,
) -> SearchDecision | None:
    query_url = normalize_compare_url(query.source_url)
    query_title = normalize_title_key(query.title)
    for document in documents:
        if query_url and normalize_compare_url(document.source_url) == query_url:
            return SearchDecision(
                is_duplicate=True,
                duplicate_target_type=target_type,
                duplicate_target_id=document.doc_id,
                reason="same_event",
                similarity=1.0,
            )
        if query.doc_id and document.doc_id == query.doc_id:
            return SearchDecision(
                is_duplicate=True,
                duplicate_target_type=target_type,
                duplicate_target_id=document.doc_id,
                reason="same_event",
                similarity=1.0,
            )
        if query_title and query_title == normalize_title_key(document.title):
            return SearchDecision(
                is_duplicate=True,
                duplicate_target_type=target_type,
                duplicate_target_id=document.doc_id,
                reason="same_event",
                similarity=1.0,
            )
    return None


def normalize_compare_url(value: str | None) -> str:
    if not value:
        return ""
    text = value.strip().lower()
    text = re.sub(r"[?#].*$", "", text)
    return text.rstrip("/")


def normalize_title_key(value: str | None) -> str:
    if not value:
        return ""
    lowered = value.strip().lower()
    normalized = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", lowered)
    return normalized or re.sub(r"\s+", " ", lowered)


def build_alert_ai_review_prompt(*, query: SearchDocument, match, target_type: str) -> str:
    return (
        "你是 Odaily Crypto信源标题提醒搜索者。判断两条标题提醒是否是同一个新闻事件。\n"
        "只输出 JSON，不输出解释。\n\n"
        "【新标题提醒】\n"
        f"标题：{query.title or ''}\n"
        f"摘要：{query.content}\n"
        f"原链接：{query.source_url or ''}\n\n"
        "【候选材料】\n"
        f"类型：{target_type}\n"
        f"ID：{match.document.doc_id}\n"
        f"标题：{match.document.title or ''}\n"
        f"摘要：{match.document.content}\n"
        f"相似度：{match.similarity:.4f}\n\n"
        'JSON格式：{"is_duplicate":true|false,"duplicate_target_type":"odaily_published|external_media_alert_history|none",'
        '"duplicate_target_id":"string","reason":"same_event|same_topic_different_event|update_of_existing_event|unrelated"}'
    )


def parse_alert_ai_review_output(value: str) -> dict[str, Any]:
    payload = json.loads(strip_code_fence(value))
    if not isinstance(payload, dict):
        raise ValueError("external media alert search AI output must be a JSON object")
    return payload


def alert_source_label(task) -> str:
    if task.source == AI_SOURCE_ALERT_TASK_SOURCE:
        return "AI信源"
    return "Crypto信源"


def alert_source_kind_label(task) -> str:
    if task.source == MAINSTREAM_MEDIA_TASK_SOURCE:
        return "Crypto信源快讯"
    if task.source == AI_SOURCE_ALERT_TASK_SOURCE:
        return "AI信源标题提醒"
    return "Crypto信源标题提醒"


def build_alert_notice(
    *,
    site_display_name: str,
    title: str,
    source_url: str | None,
    source_label: str = "Crypto信源",
) -> str:
    text = f"{source_label}标题提醒：{site_display_name}｜{title}"
    if source_url and source_url.strip() and title.strip().rstrip("/") != source_url.strip().rstrip("/"):
        text += f"\n{source_url.strip()}"
    return text


def strip_code_fence(value: str) -> str:
    text = value.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def _search_cache_path_for_repository(repository: Any):
    paths = get_paths()
    if type(repository).__name__.startswith("SQLite"):
        return paths.searcher_cache_path
    return paths.processed_dir / "searcher" / f"test-alert-searcher-{uuid4().hex}.sqlite"
