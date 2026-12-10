from __future__ import annotations

from datetime import datetime, timedelta
import threading
from typing import Any, Callable

from packages.common.pg_native import connect_postgres

from .matching import (
    build_default_alias_map,
    find_best_newsflash_match,
    normalize_sender_name,
    resolve_contributor_person_key,
)


class WeChatContributionMatcher:
    """Match delayed WeChat contribution candidates to published Odaily newsflashes."""

    def __init__(
        self,
        repository: Any,
        newsflash_operations: Any,
        *,
        threshold: float = 0.80,
        reference_loader: Callable[[datetime, datetime], list[dict[str, Any]]] | None = None,
        fact_loader: Callable[[str], dict[str, Any] | None] | None = None,
        alias_loader: Callable[[], dict[str, str]] | None = None,
    ) -> None:
        self.repository = repository
        self.newsflash_operations = newsflash_operations
        self.threshold = float(threshold)
        self._reference_loader = reference_loader or self._load_reference_items_pg
        self._fact_loader = fact_loader or self._load_fact_pg
        self._alias_loader = alias_loader or self.load_alias_map

    def load_alias_map(self) -> dict[str, str]:
        mapping = build_default_alias_map()
        try:
            with connect_postgres(schema="main", application_name="odaily-wechat-aliases") as conn:
                roster_rows = conn.execute(
                    "SELECT person_key, display_name FROM main.newsflash_roster WHERE active = true"
                ).fetchall()
                for row in roster_rows:
                    pk = str(row["person_key"]).strip().lower()
                    for val in (pk, str(row["display_name"] or "")):
                        norm = normalize_sender_name(val)
                        if norm:
                            mapping[norm] = pk
                alias_rows = conn.execute(
                    """
                    SELECT a.alias_display, a.person_key
                    FROM main.newsflash_roster_aliases a
                    JOIN main.newsflash_roster r USING (person_key)
                    WHERE r.active = true
                    """
                ).fetchall()
                for row in alias_rows:
                    pk = str(row["person_key"]).strip().lower()
                    norm = normalize_sender_name(str(row["alias_display"] or ""))
                    if norm:
                        mapping[norm] = pk
        except Exception as exc:
            print(f"[odaily] wechat contribution alias load fallback: {exc}")
        return mapping

    def _load_reference_items_pg(self, window_start: datetime, window_end: datetime) -> list[dict[str, Any]]:
        with connect_postgres(schema="main", application_name="odaily-wechat-ref-lookup") as conn:
            rows = conn.execute(
                """
                SELECT source_item_id, title, published_at
                FROM main.odaily_reference_items
                WHERE published_at >= %s AND published_at <= %s
                ORDER BY published_at DESC
                LIMIT 200
                """,
                (window_start, window_end),
            ).fetchall()
        return [dict(row) for row in rows]

    def _load_fact_pg(self, source_item_id: str) -> dict[str, Any] | None:
        with connect_postgres(schema="main", application_name="odaily-wechat-fact-check") as conn:
            row = conn.execute(
                """
                SELECT is_contribution, contributor_person_key
                FROM main.newsflash_operation_facts
                WHERE source_item_id = %s
                """,
                (source_item_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def process_due(self, limit: int = 20) -> dict[str, int]:
        due = self.repository.claim_due_candidates(limit=limit)
        stats = {"checked": 0, "matched": 0, "retrying": 0, "unmatched": 0, "unmapped": 0, "skipped": 0}
        if not due:
            return stats

        alias_map = self._alias_loader()
        for cand in due:
            stats["checked"] += 1
            cand_id = int(cand["id"])
            person_key = cand.get("sender_person_key") or resolve_contributor_person_key(
                str(cand.get("sender_raw") or ""),
                is_self=bool(cand.get("is_self")),
                alias_map=alias_map,
            )
            if not person_key:
                self.repository.update_match_result(
                    cand_id,
                    status="unmapped",
                    match_note=f"群昵称未映射到人员表：{cand.get('sender_raw') or ''}",
                )
                stats["unmapped"] += 1
                continue

            captured_at = cand["captured_at"]
            received_at = cand["received_at"]
            anchor_min = min(captured_at, received_at)
            anchor_max = max(captured_at, received_at)
            refs = self._reference_loader(
                anchor_min - timedelta(minutes=2),
                anchor_max + timedelta(minutes=10),
            )
            matched = find_best_newsflash_match(
                str(cand.get("title") or ""),
                refs,
                threshold=self.threshold,
            )
            if matched is None:
                if cand.get("status") == "pending":
                    self.repository.update_match_result(
                        cand_id,
                        status="retrying",
                        sender_person_key=person_key,
                        match_note="5分钟首查未命中，待10分钟复查",
                    )
                    stats["retrying"] += 1
                else:
                    self.repository.update_match_result(
                        cand_id,
                        status="unmatched",
                        sender_person_key=person_key,
                        match_note="10分钟窗口内未找到相似度>=80%的已发快讯",
                    )
                    stats["unmatched"] += 1
                continue

            best_item, score = matched
            source_id = str(best_item["source_item_id"])
            best_title = str(best_item.get("title") or "")
            existing = self._fact_loader(source_id)
            if existing and (existing.get("is_contribution") or existing.get("contributor_person_key")):
                self.repository.update_match_result(
                    cand_id,
                    status="skipped_already_marked",
                    sender_person_key=person_key,
                    matched_source_item_id=source_id,
                    matched_title=best_title,
                    match_score=round(score, 4),
                    match_note=f"已有贡献者({existing.get('contributor_person_key') or '已标记'})，跳过覆盖",
                )
                stats["skipped"] += 1
                continue

            self.newsflash_operations.update_newsflash(
                {
                    "source_item_id": source_id,
                    "patch": {
                        "is_contribution": True,
                        "contributor_person_key": person_key,
                        "contribution_type": "regular",
                    },
                },
                actor_email="wechat-contribution@system",
            )
            self.repository.update_match_result(
                cand_id,
                status="matched",
                sender_person_key=person_key,
                matched_source_item_id=source_id,
                matched_title=best_title,
                match_score=round(score, 4),
                match_note=f"已标记为 {person_key} 贡献快讯（相似度 {score:.1%}）",
            )
            stats["matched"] += 1

        return stats


class WeChatContributionWorker:
    """Periodic background matcher for WeChat contribution candidates."""

    def __init__(self, matcher: WeChatContributionMatcher, *, interval_seconds: float = 30.0) -> None:
        self.matcher = matcher
        self.interval_seconds = max(5.0, float(interval_seconds))
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="wechat-contribution-matcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        print("[odaily] wechat contribution matcher started")
        while not self._stop_event.is_set():
            try:
                stats = self.matcher.process_due(limit=20)
                if stats["matched"] or stats["unmapped"]:
                    print(
                        "[odaily] wechat contribution tick "
                        f"checked={stats['checked']} matched={stats['matched']} "
                        f"retrying={stats['retrying']} unmatched={stats['unmatched']} "
                        f"unmapped={stats['unmapped']} skipped={stats['skipped']}"
                    )
            except Exception as exc:
                print(f"[odaily] wechat contribution tick failed: {exc}")
            self._stop_event.wait(self.interval_seconds)
