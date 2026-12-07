from __future__ import annotations

import os
import time
from typing import Any

from packages.common.heartbeat import HeartbeatThrottle
from packages.common.source_exclusions import create_source_exclusion_repository, is_source_excluded
from packages.common.storage import load_storage_settings
from packages.editor_plugin_feed_writer import LocalEditorPluginFeedWriter

from .alerts import plugin_alert_summary
from .ai import FactReviewAI
from .engine import FactReviewEngine
from .original import deterministic_reason, linked_material, resolve_original
from .repository import FactReviewRepository
from .settings import FactAuditorSettings


class FactAuditorWorker:
    def __init__(self, repository: FactReviewRepository, settings: FactAuditorSettings, *, ai=None) -> None:
        self.repository = repository
        self.settings = settings
        if load_storage_settings().backend == "postgres":
            from packages.editor_plugin_postgres_feed import PostgresFactAuditorFeedWriter

            self.feed_writer = PostgresFactAuditorFeedWriter()
        else:
            self.feed_writer = LocalEditorPluginFeedWriter()
        self.worker_id = "fact-auditor-" + str(os.getpid())
        self.engine = FactReviewEngine(ai or FactReviewAI(settings), max_questions=settings.max_search_questions)
        self.exclusions = create_source_exclusion_repository(path=repository.path)
        if load_storage_settings().backend == "postgres":
            heartbeat_writer = repository.record_worker_heartbeat
        else:
            from packages.auditor.sqlite_repository import SQLiteAuditorRepository

            heartbeat_repo = SQLiteAuditorRepository(repository.path)
            heartbeat_repo.init_schema()
            heartbeat_writer = heartbeat_repo.record_worker_heartbeat
        self.heartbeat = HeartbeatThrottle(component="fact_auditor", worker_id=self.worker_id,
            writer=lambda component, worker_id, status, success, error, metadata: heartbeat_writer(
                component=component, worker_id=worker_id, status=status, success=success, error=error, metadata=metadata))

    def run_once(self) -> dict[str, Any] | None:
        from packages.ai_text_self_upgrade.prompt_runtime import fact_prompt_snapshot

        prompt_snapshot, policy_version, prompt_versions = fact_prompt_snapshot()
        task = self.repository.claim(worker_id=self.worker_id, lookback_minutes=self.settings.lookback_minutes,
            max_attempts=self.settings.max_attempts, start_after=self.settings.start_after,
            lock_seconds=max(60, int(self.settings.request_timeout + 60)), policy_version=policy_version)
        if task is None:
            self.heartbeat.send(status="ok", success=True, metadata={"processed": 0})
            return None
        try:
            linked = (self.repository.linked_material(task) if hasattr(self.repository, "linked_material")
                      else linked_material(self.repository.path, task))
            reason = deterministic_reason(task, linked)
            matched = []
            if not reason:
                for group in self.exclusions.list_enabled_rule_groups():
                    if is_source_excluded([group], scopes=["fact_auditor"], title_texts=[task["title"]], body_texts=[task["content"]]):
                        matched.append({"rule_key": group.rule_key, "name": group.name, "terms": list(group.terms), "match_target": group.match_target})
                if matched:
                    reason = "命中事实审核者排除规则：" + "、".join(x["name"] for x in matched)
            if reason:
                result = {"status": "exempt", "reason": reason, "summary": reason, "exclusion_rules": matched, "stages": {}}
            else:
                result = self.engine.review(title=task["title"] or "", content=task["content"],
                    original_loader=lambda: resolve_original(self.repository.path, task, linked),
                    source_item_id=str(task["source_item_id"]), prompt_snapshot=prompt_snapshot,
                    prompt_versions=prompt_versions)
        except Exception as exc:
            result = {"status": "failed", "reason": "", "summary": "事实审查执行失败", "error": str(exc)[:1000], "stages": {}}
        saved = self.repository.save(task, result, worker_id=self.worker_id)
        if saved is False:
            self.heartbeat.send(status="ok", success=True, metadata={"processed": 0, "stale_claim": task["id"]})
            return {"source_item_id": task["source_item_id"], "check_id": task["id"], "status": "stale_claim"}
        if result["status"] == "flagged":
            try:
                self.feed_writer.upsert_fact_auditor_alert(
                    check_id=task["id"],
                    source_item_id=task["source_item_id"],
                    source_url=task.get("source_url"),
                    title=task.get("title"),
                    summary=plugin_alert_summary(result),
                    audit_result=result,
                )
            except Exception as exc:
                print(f"[odaily] local feed write skipped fact_check_id={task['id']} error={exc}")
        self.heartbeat.send(status="failed" if result["status"] == "failed" else "ok", success=result["status"] != "failed",
            error=result.get("error"), metadata={"processed": 1, "source_item_id": task["source_item_id"], "result": result["status"]})
        return {"source_item_id": task["source_item_id"], "check_id": task["id"], **result}

    def run_forever(self) -> None:
        while True:
            try:
                for _ in range(self.settings.max_items_per_run):
                    result = self.run_once()
                    if result is None:
                        break
                    print(f"[odaily] fact auditor id={result['source_item_id']} result={result['status']}", flush=True)
                    if result["status"] == "failed":
                        break
            except Exception as exc:
                print(f"[odaily] fact auditor round failed: {exc}", flush=True)
            time.sleep(self.settings.interval_seconds)
