from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from packages.common.storage import connect_sqlite
from packages.competitor_monitor.events import EventAssignment
from packages.competitor_monitor.fetchers import NewsflashItem
from packages.competitor_monitor.sqlite_repository import SQLiteCompetitorMonitorRepository
from packages.competitor_monitor.worker import CompetitorMonitorWorker
from packages.newsflash_operations import NewsflashOperationsRepository
from packages.newsflash_metadata import record_newsflash_delivery
from packages.x_processing.sqlite_repository import SQLITE_SCHEMA_SQL

from openpyxl import Workbook


SHANGHAI = ZoneInfo("Asia/Shanghai")


class NewsflashOperationsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "odaily.sqlite"
        with connect_sqlite(self.path) as conn:
            conn.executescript(SQLITE_SCHEMA_SQL)
            conn.commit()
        self.repository = NewsflashOperationsRepository(self.path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def add_reference(self, source_item_id: str, title: str, published_at: str) -> None:
        with connect_sqlite(self.path) as conn:
            conn.execute(
                "INSERT INTO odaily_reference_items(source_item_id,title,content,published_at) VALUES (?,?,?,?)",
                (source_item_id, title, title, published_at),
            )
            conn.commit()

    def test_newsflash_list_exposes_source_priority_and_historical_state(self) -> None:
        self.add_reference("metadata-current", "新产品上线", "2026-10-20T03:00:00+00:00")
        self.add_reference("metadata-meme", "Meme市值里程碑", "2026-10-20T03:05:00+00:00")
        self.add_reference("metadata-old", "历史快讯", "2026-07-20T03:00:00+00:00")
        record_newsflash_delivery(
            self.path,
            delivery_key="source-task-1",
            origin_key="x",
            title="新产品上线",
            response_text='{"data":{"id":"metadata-current"}}',
            pushed_at="2026-10-20T03:00:00+00:00",
            priority_status="evaluated",
            priority_level="high",
            priority_reason="产品上线可能影响读者决策。",
        )
        record_newsflash_delivery(
            self.path,
            delivery_key="source-task-meme",
            origin_key="meme",
            title="Meme市值里程碑",
            response_text='{"id":"metadata-meme"}',
            pushed_at="2026-10-20T03:05:00+00:00",
            priority_status="not_applicable",
        )

        current = self.repository.list_newsflashes({"search": "metadata-current"})["items"][0]
        meme = self.repository.list_newsflashes({"search": "metadata-meme"})["items"][0]
        old = self.repository.list_newsflashes({"search": "metadata-old"})["items"][0]

        self.assertEqual(current["origin_label"], "X")
        self.assertEqual(current["priority_level"], "high")
        self.assertEqual(current["priority_reason"], "产品上线可能影响读者决策。")
        self.assertEqual(meme["origin_label"], "Meme 速递")
        self.assertEqual(meme["priority_status"], "not_applicable")
        self.assertEqual(old["origin_label"], "历史未记录")
        self.assertEqual(old["priority_status"], "historical")
        self.assertEqual(old["duplicate_status"], "historical")

    def test_newsflash_list_reads_text_review_for_current_content_only(self) -> None:
        self.add_reference("text-review-current", "文本审查标题", "2026-10-20T03:00:00+00:00")
        title = "文本审查标题"
        content = "文本审查标题"
        current_hash = hashlib.md5(f"{title}\n{content}".encode("utf-8"), usedforsecurity=False).hexdigest()
        with connect_sqlite(self.path) as conn:
            conn.execute(
                """CREATE TABLE auditor_checks (
                    id integer PRIMARY KEY AUTOINCREMENT, source_item_id text NOT NULL,
                    content_hash text NOT NULL, status text NOT NULL, audit_result text NOT NULL DEFAULT '{}',
                    updated_at text NOT NULL DEFAULT CURRENT_TIMESTAMP
                )"""
            )
            conn.execute(
                "INSERT INTO auditor_checks(source_item_id,content_hash,status,audit_result) VALUES (?,?,?,?)",
                ("text-review-current", current_hash, "flagged", json.dumps({"summary": "正文有重复词。"})),
            )
            conn.execute(
                "INSERT INTO auditor_checks(source_item_id,content_hash,status) VALUES (?,?,?)",
                ("text-review-current", "older-content-hash", "passed"),
            )
            conn.commit()

        row = self.repository.list_newsflashes({"search": "text-review-current"})["items"][0]

        self.assertEqual(row["text_review"]["status"], "flagged")
        self.assertEqual(row["text_review"]["summary"], "正文有重复词。")
        self.assertEqual(row["read_status"], "not_synced")

    def test_source_facts_map_aliases_and_reconcile_ai(self) -> None:
        self.add_reference("1", "Human", "2026-07-20T09:00:00+08:00")
        self.add_reference("2", "Automated", "2026-07-20T10:00:00+08:00")
        with connect_sqlite(self.path) as conn:
            conn.execute("INSERT INTO tasks(source,source_item_id,content) VALUES ('x','x-1','source')")
            task_id = conn.execute("SELECT id FROM tasks WHERE source_item_id='x-1'").fetchone()[0]
            conn.execute(
                "INSERT INTO x_task_pipeline(task_id,final_title,publish_completed_at) VALUES (?,?,?)",
                (task_id, "Automated", "2026-07-20T09:58:00+08:00"),
            )
            conn.commit()

        result = self.repository.upsert_source_facts([
            {"source_item_id": "1", "operator_raw": "蔡聪", "view_count": 100, "is_pushed": 1},
            {"source_item_id": "2", "operator_raw": None, "view_count": 200, "is_pushed": 0},
        ])

        self.assertEqual(result["matched"], 2)
        with connect_sqlite(self.path) as conn:
            human = conn.execute("SELECT * FROM newsflash_operation_facts WHERE source_item_id='1'").fetchone()
            automated = conn.execute("SELECT * FROM newsflash_operation_facts WHERE source_item_id='2'").fetchone()
        self.assertEqual(human["publisher_person_key"], "harbour")
        self.assertEqual(human["publisher_kind"], "human")
        self.assertEqual(automated["publisher_kind"], "odaily_ai")

    def test_newsflash_list_does_not_reconcile_missing_operation_fact(self) -> None:
        self.add_reference("missing-odaily-fact", "Missing operation fact", "2026-07-20T10:00:00+08:00")
        with connect_sqlite(self.path) as conn:
            conn.execute("INSERT INTO tasks(source,source_item_id,content) VALUES ('x','missing-task','source')")
            task_id = conn.execute("SELECT id FROM tasks WHERE source_item_id='missing-task'").fetchone()[0]
            conn.execute(
                "INSERT INTO x_task_pipeline(task_id,final_title,publish_completed_at) VALUES (?,?,?)",
                (task_id, "Missing operation fact", "2026-07-20T09:58:00+08:00"),
            )
            conn.commit()

        with patch.object(self.repository, "_match_odaily_task", side_effect=AssertionError("read path must not reconcile publishers")):
            result = self.repository.list_newsflashes({"search": "missing-odaily-fact"})
            summary = self.repository.get_summary({"week_start": "2026-07-20"})

        self.assertEqual(result["items"][0]["publisher_kind"], "other_ai")
        odaily_row = next(row for row in summary["rows"] if row["person_key"] == "odaily_ai")
        self.assertEqual(odaily_row["published_count"], 0)
        with connect_sqlite(self.path) as conn:
            fact = conn.execute(
                "SELECT publisher_kind FROM newsflash_operation_facts WHERE source_item_id=?",
                ("missing-odaily-fact",),
            ).fetchone()
        self.assertIsNone(fact)

    def test_newsflash_list_does_not_reclassify_unlocked_null_publisher_fact(self) -> None:
        self.add_reference("null-odaily-fact", "Null publisher fact", "2026-07-20T10:00:00+08:00")
        with connect_sqlite(self.path) as conn:
            conn.execute(
                "INSERT INTO newsflash_operation_facts(source_item_id,operator_raw,publisher_kind) VALUES (?,?,?)",
                ("null-odaily-fact", None, None),
            )
            conn.execute("INSERT INTO tasks(source,source_item_id,content) VALUES ('x','null-task','source')")
            task_id = conn.execute("SELECT id FROM tasks WHERE source_item_id='null-task'").fetchone()[0]
            conn.execute(
                "INSERT INTO x_task_pipeline(task_id,final_title,publish_completed_at) VALUES (?,?,?)",
                (task_id, "Null publisher fact", "2026-07-20T09:58:00+08:00"),
            )
            conn.commit()

        result = self.repository.list_newsflashes({"search": "null-odaily-fact"})

        self.assertEqual(result["items"][0]["publisher_kind"], "other_ai")

    def test_newsflash_list_normalizes_historical_odaily_operator_name(self) -> None:
        self.add_reference("historical-odaily-name", "Historical OdAIly name", "2026-07-20T10:00:00+08:00")
        with connect_sqlite(self.path) as conn:
            conn.execute(
                "INSERT INTO newsflash_operation_facts(source_item_id,operator_raw,publisher_kind) VALUES (?,?,?)",
                ("historical-odaily-name", "OdAily", "human_unmapped"),
            )
            conn.commit()

        result = self.repository.list_newsflashes({"search": "historical-odaily-name"})

        self.assertEqual(result["items"][0]["publisher_kind"], "odaily_ai")

    def test_contribution_is_required_and_excluded_from_shift_summary(self) -> None:
        self.add_reference("10", "Counted", "2026-07-20T09:00:00+08:00")
        self.add_reference("11", "Contribution", "2026-07-20T10:00:00+08:00")
        self.repository.upsert_source_facts([
            {"source_item_id": "10", "operator_raw": "Z", "view_count": 100, "is_pushed": 1},
            {"source_item_id": "11", "operator_raw": "Zoey", "view_count": 500, "is_pushed": 1},
        ])
        self.repository.save_day_mode({"date": "2026-07-20", "mode": "three"}, actor_email="test@example.com")
        self.repository.save_assignment(
            {"date": "2026-07-20", "shift_key": "morning", "person_key": "zoey"},
            actor_email="test@example.com",
        )
        self.repository.update_newsflash(
            {
                "source_item_id": "11",
                "patch": {"is_contribution": True, "contributor_person_key": "asher", "contribution_type": "night"},
            },
            actor_email="test@example.com",
        )

        summary = self.repository.get_summary({"week_start": "2026-07-20"})
        morning = next(row for row in summary["rows"] if row["date"] == "2026-07-20" and row["shift_key"] == "morning")
        self.assertEqual(morning["published_count"], 1)
        self.assertEqual(morning["average_views"], 100)
        contributions = self.repository.list_contributions({"week_start": "2026-07-20"})
        asher = next(group for group in contributions["groups"] if group["person_key"] == "asher")
        self.assertEqual(asher["count"], 1)

    def test_any_publisher_kind_can_be_marked_as_contribution(self) -> None:
        self.add_reference("odaily-ai-contribution", "OdAIly contribution", "2026-07-20T10:00:00+08:00")
        self.add_reference("other-ai-contribution", "Other AI contribution", "2026-07-20T11:00:00+08:00")
        self.add_reference("pending-ai-contribution", "Pending AI contribution", "2026-07-20T12:00:00+08:00")
        self.repository.upsert_source_facts([
            {"source_item_id": "odaily-ai-contribution", "operator_raw": None, "view_count": 100, "is_pushed": 0},
            {"source_item_id": "other-ai-contribution", "operator_raw": None, "view_count": 100, "is_pushed": 0},
            {"source_item_id": "pending-ai-contribution", "operator_raw": None, "view_count": 100, "is_pushed": 0},
        ])
        with connect_sqlite(self.path) as conn:
            conn.execute(
                "UPDATE newsflash_operation_facts SET publisher_kind='odaily_ai' WHERE source_item_id=?",
                ("odaily-ai-contribution",),
            )
            conn.execute(
                "UPDATE newsflash_operation_facts SET publisher_kind='other_ai' WHERE source_item_id=?",
                ("other-ai-contribution",),
            )
            conn.execute(
                "UPDATE newsflash_operation_facts SET publisher_kind='pending_ai' WHERE source_item_id=?",
                ("pending-ai-contribution",),
            )
            conn.commit()

        self.repository.update_newsflash(
            {
                "source_item_id": "odaily-ai-contribution",
                "patch": {"contributor_person_key": "asher", "is_contribution": True, "contribution_type": "night"},
            },
            actor_email="test@example.com",
        )
        self.repository.update_newsflash(
            {
                "source_item_id": "other-ai-contribution",
                "patch": {"contributor_person_key": "asher", "is_contribution": True},
            },
            actor_email="test@example.com",
        )

        result = self.repository.list_newsflashes({"search": "odaily-ai-contribution"})
        self.assertTrue(result["items"][0]["is_contribution"])
        self.assertEqual(result["items"][0]["contributor_person_key"], "asher")
        self.assertEqual(result["items"][0]["contribution_type"], "night")
        other_result = self.repository.list_newsflashes({"search": "other-ai-contribution"})
        self.assertTrue(other_result["items"][0]["is_contribution"])
        self.assertEqual(other_result["items"][0]["contributor_person_key"], "asher")
        self.repository.update_newsflash(
            {
                "source_item_id": "pending-ai-contribution",
                "patch": {"contributor_person_key": "asher", "is_contribution": True},
            },
            actor_email="test@example.com",
        )
        pending_result = self.repository.list_newsflashes({"search": "pending-ai-contribution"})
        self.assertTrue(pending_result["items"][0]["is_contribution"])
        self.assertEqual(pending_result["items"][0]["contributor_person_key"], "asher")

    def test_contribution_first_source_can_be_overridden_and_cleared(self) -> None:
        self.add_reference("first-source-override", "可修正首发单位", "2026-08-10T10:00:00+08:00")
        self.repository.upsert_source_facts([
            {"source_item_id": "first-source-override", "operator_raw": "Z", "view_count": 100, "is_pushed": 0},
        ])
        self.repository.update_newsflash(
            {
                "source_item_id": "first-source-override",
                "patch": {
                    "is_contribution": True,
                    "contributor_person_key": "asher",
                    "first_source_override": "blockbeats",
                },
            },
            actor_email="test@example.com",
        )

        contributions = self.repository.list_contributions({"week_start": "2026-08-10"})
        item = next(group for group in contributions["groups"] if group["person_key"] == "asher")["items"][0]
        self.assertEqual(item["first_publication"]["status"], "ready")
        self.assertEqual(item["first_publication"]["label"], "BlockBeats")
        self.assertEqual(item["first_publication"]["override_source"], "blockbeats")
        filtered = self.repository.list_newsflashes({"first_status": "ready", "first_source": "blockbeats"})
        self.assertEqual([row["source_item_id"] for row in filtered["items"]], ["first-source-override"])

        self.repository.update_newsflash(
            {"source_item_id": "first-source-override", "patch": {"first_source_override": None}},
            actor_email="test@example.com",
        )
        cleared = self.repository.list_contributions({"week_start": "2026-08-10"})
        cleared_item = next(group for group in cleared["groups"] if group["person_key"] == "asher")["items"][0]
        self.assertEqual(cleared_item["first_publication"]["status"], "unmatched")
        self.assertIsNone(cleared_item["first_publication"]["override_source"])

        with self.assertRaises(ValueError):
            self.repository.update_newsflash(
                {"source_item_id": "first-source-override", "patch": {"first_source_override": "unknown"}},
                actor_email="test@example.com",
            )

    def test_excluded_first_source_is_explicitly_labeled(self) -> None:
        self.add_reference("excluded-first-source", "竞品排除快讯", "2026-08-10T10:00:00+08:00")
        with connect_sqlite(self.path) as conn:
            conn.execute(
                "INSERT INTO newsflash_event_exclusions(source,source_item_id,title) VALUES (?,?,?)",
                ("odaily", "excluded-first-source", "竞品排除快讯"),
            )
            conn.commit()

        result = self.repository.list_newsflashes({"search": "excluded-first-source"})
        self.assertEqual(result["items"][0]["first_publication"]["label"], "事件已排除（未参与事件归并）")

    def test_contribution_scores_use_all_pushed_baseline_and_exact_bands(self) -> None:
        references = [
            ("score-base-1", "Baseline one", "2026-08-10T08:00:00+08:00"),
            ("score-base-2", "Baseline two", "2026-08-10T08:05:00+08:00"),
            ("score-below", "Below half", "2026-08-10T09:00:00+08:00"),
            ("score-half", "Exactly half", "2026-08-10T09:05:00+08:00"),
            ("score-three-quarter", "Exactly three quarters", "2026-08-10T09:10:00+08:00"),
            ("score-two-a", "Exactly two A", "2026-08-10T09:15:00+08:00"),
            ("score-over-two-a", "Over two A", "2026-08-10T09:20:00+08:00"),
            ("score-night", "Night fixed score", "2026-08-10T09:25:00+08:00"),
            ("score-ppp-missing", "PPP fixed score", "2026-08-10T09:30:00+08:00"),
            ("score-regular-missing", "Regular missing view", "2026-08-10T09:35:00+08:00"),
        ]
        for values in references:
            self.add_reference(*values)
        self.repository.upsert_source_facts([
            {"source_item_id": "score-base-1", "operator_raw": None, "view_count": 100, "is_pushed": 1},
            {"source_item_id": "score-base-2", "operator_raw": None, "view_count": 300, "is_pushed": 1},
            {"source_item_id": "score-below", "operator_raw": "Z", "view_count": 99, "is_pushed": 0},
            {"source_item_id": "score-half", "operator_raw": "Z", "view_count": 100, "is_pushed": 0},
            {"source_item_id": "score-three-quarter", "operator_raw": "Z", "view_count": 150, "is_pushed": 0},
            {"source_item_id": "score-two-a", "operator_raw": "Z", "view_count": 400, "is_pushed": 0},
            {"source_item_id": "score-over-two-a", "operator_raw": "Z", "view_count": 401, "is_pushed": 0},
            {"source_item_id": "score-night", "operator_raw": "Z", "view_count": 1000, "is_pushed": 0},
            {"source_item_id": "score-ppp-missing", "operator_raw": "Z", "view_count": None, "is_pushed": 0},
            {"source_item_id": "score-regular-missing", "operator_raw": "Z", "view_count": None, "is_pushed": 0},
        ])
        self.assign_morning("2026-08-10")
        for source_item_id, contribution_type in (
            ("score-below", "regular"),
            ("score-half", "regular"),
            ("score-three-quarter", "regular"),
            ("score-two-a", "regular"),
            ("score-over-two-a", "regular"),
            ("score-night", "night"),
            ("score-ppp-missing", "ppp"),
            ("score-regular-missing", "regular"),
        ):
            self.repository.update_newsflash(
                {
                    "source_item_id": source_item_id,
                    "patch": {"is_contribution": True, "contributor_person_key": "asher", "contribution_type": contribution_type},
                },
                actor_email="test@example.com",
            )

        result = self.repository.list_contributions({"week_start": "2026-08-10"})

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["baseline"], {"pushed_count": 2, "known_view_count": 2, "average_views": 200})
        asher = next(group for group in result["groups"] if group["person_key"] == "asher")
        items = {item["source_item_id"]: item for item in asher["items"]}
        self.assertEqual(asher["count"], 8)
        self.assertEqual(items["score-below"]["score"], 0)
        self.assertEqual(items["score-half"]["score"], 0.25)
        self.assertEqual(items["score-three-quarter"]["score"], 0.5)
        self.assertEqual(items["score-two-a"]["score"], 0.5)
        self.assertEqual(items["score-over-two-a"]["base_score"], 1.0)
        self.assertEqual(items["score-over-two-a"]["high_view_bonus"], 0)
        self.assertEqual(items["score-over-two-a"]["score"], 1.0)
        self.assertEqual(items["score-night"]["base_score"], 0.5)
        self.assertEqual(items["score-night"]["high_view_bonus"], 0)
        self.assertEqual(items["score-night"]["score"], 0.5)
        self.assertEqual(items["score-ppp-missing"]["score"], 0.5)
        self.assertEqual(items["score-regular-missing"]["score"], 0)
        self.assertEqual(asher["base_score_total"], 3.25)
        self.assertEqual(asher["base_score_capped"], 3.25)
        self.assertEqual(asher["high_view_bonus_count"], 0)
        self.assertEqual(asher["high_view_bonus"], 0)
        self.assertEqual(asher["total_score"], 3.25)

    def test_contribution_exclusion_rules_zero_existing_items_and_explain_reason(self) -> None:
        for source_item_id, title, published_at in (
            ("exclusion-base", "Baseline", "2026-08-10T08:00:00+08:00"),
            ("exclusion-regular", "Regular source", "2026-08-10T09:00:00+08:00"),
            ("exclusion-competitor", "Competitor first", "2026-08-10T10:00:00+08:00"),
            ("exclusion-normal", "Normal contribution", "2026-08-10T11:00:00+08:00"),
        ):
            self.add_reference(source_item_id, title, published_at)
        self.repository.upsert_source_facts([
            {"source_item_id": "exclusion-base", "operator_raw": None, "view_count": 100, "is_pushed": 1},
            {"source_item_id": "exclusion-regular", "operator_raw": "Z", "view_count": 200, "is_pushed": 0},
            {"source_item_id": "exclusion-competitor", "operator_raw": "Z", "view_count": 300, "is_pushed": 0},
            {"source_item_id": "exclusion-normal", "operator_raw": "Z", "view_count": 200, "is_pushed": 0},
        ])
        for source_item_id in ("exclusion-regular", "exclusion-competitor", "exclusion-normal"):
            self.repository.update_newsflash(
                {
                    "source_item_id": source_item_id,
                    "patch": {"is_contribution": True, "contributor_person_key": "asher", "contribution_type": "regular"},
                },
                actor_email="test@example.com",
            )

        before_rules = self.repository.list_contributions({"week_start": "2026-08-10"})
        before_items = {item["source_item_id"]: item for item in next(group for group in before_rules["groups"] if group["person_key"] == "asher")["items"]}
        self.assertEqual(before_items["exclusion-regular"]["score"], 0.5)
        self.assertEqual(before_items["exclusion-competitor"]["score"], 1.0)

        with connect_sqlite(self.path) as conn:
            conn.execute(
                "UPDATE odaily_reference_items SET raw_payload=? WHERE source_item_id=?",
                (json.dumps({"sourceUrl": "https://x.com/LinChen91162689/status/1"}), "exclusion-regular"),
            )
            conn.commit()
        events = SQLiteCompetitorMonitorRepository(self.path)
        records = events.upsert_newsflash_items([
            NewsflashItem(source="blockbeats", source_item_id="b-exclusion", title="Competitor first", content="x", published_at="2026-08-10T09:59:00+08:00"),
            NewsflashItem(source="odaily", source_item_id="exclusion-competitor", title="Competitor first", content="x", published_at="2026-08-10T10:00:00+08:00"),
        ])
        event_id = events.create_event_with_source(records[0])
        events.assign_item_to_event(EventAssignment(
            item_id=records[1].id, event_id=event_id, role="supporting", match_method="test",
            similarity=1.0, matched_item_id=records[0].id, ai_result={}, needs_review=False,
        ))

        result = self.repository.list_contributions({"week_start": "2026-08-10"})
        asher = next(group for group in result["groups"] if group["person_key"] == "asher")
        items = {item["source_item_id"]: item for item in asher["items"]}
        self.assertEqual(items["exclusion-regular"]["score"], 0)
        self.assertEqual(items["exclusion-regular"]["score_before_exclusion"], 0.5)
        self.assertTrue(items["exclusion-regular"]["score_zeroed_by_rules"])
        self.assertEqual(items["exclusion-regular"]["score_exclusion_reasons"], ["regular_source"])
        self.assertEqual(items["exclusion-competitor"]["score"], 0)
        self.assertEqual(items["exclusion-competitor"]["score_before_exclusion"], 1.0)
        self.assertTrue(items["exclusion-competitor"]["score_zeroed_by_rules"])
        self.assertEqual(items["exclusion-competitor"]["score_exclusion_reasons"], ["competitor_first"])
        self.assertEqual(items["exclusion-normal"]["score"], 0.5)
        self.assertEqual(asher["total_score"], 0.5)

    def test_contribution_score_cap_limits_final_score_after_bonus(self) -> None:
        references = [("cap-base", "Baseline", "2026-08-11T08:00:00+08:00")]
        references += [(f"cap-asher-{index}", f"Asher {index}", "2026-08-11T09:00:00+08:00") for index in range(30)]
        references += [(f"cap-zoey-{index}", f"Zoey {index}", "2026-08-11T10:00:00+08:00") for index in range(29)]
        references.append(("cap-zoey-high", "Zoey high", "2026-08-11T10:05:00+08:00"))
        for values in references:
            self.add_reference(*values)
        facts = [{"source_item_id": "cap-base", "operator_raw": None, "view_count": 100, "is_pushed": 1}]
        facts += [{"source_item_id": f"cap-asher-{index}", "operator_raw": "Z", "view_count": 100, "is_pushed": 0} for index in range(30)]
        facts += [{"source_item_id": f"cap-zoey-{index}", "operator_raw": "Z", "view_count": 100, "is_pushed": 0} for index in range(29)]
        facts.append({"source_item_id": "cap-zoey-high", "operator_raw": "Z", "view_count": 201, "is_pushed": 0})
        self.repository.upsert_source_facts(facts)
        self.assign_morning("2026-08-11")
        for source_item_id, contributor_person_key in (
            *[(f"cap-asher-{index}", "asher") for index in range(30)],
            *[(f"cap-zoey-{index}", "zoey") for index in range(29)],
            ("cap-zoey-high", "zoey"),
        ):
            self.repository.update_newsflash(
                {
                    "source_item_id": source_item_id,
                    "patch": {"is_contribution": True, "contributor_person_key": contributor_person_key, "contribution_type": "regular"},
                },
                actor_email="test@example.com",
            )

        result = self.repository.list_contributions({"week_start": "2026-08-11"})

        asher = next(group for group in result["groups"] if group["person_key"] == "asher")
        zoey = next(group for group in result["groups"] if group["person_key"] == "zoey")
        self.assertEqual(asher["base_score_total"], 15)
        self.assertEqual(asher["base_score_capped"], 5)
        self.assertEqual(asher["total_score"], 5)
        self.assertEqual(zoey["base_score_total"], 15.5)
        self.assertEqual(zoey["base_score_capped"], 5)
        self.assertEqual(zoey["high_view_bonus_count"], 1)
        self.assertEqual(zoey["total_score"], 5.5)

    def test_contribution_score_keeps_special_types_when_baseline_is_insufficient(self) -> None:
        for source_item_id, title, published_at in (
            ("insufficient-regular", "Regular", "2026-08-31T09:00:00+08:00"),
            ("insufficient-night", "Night", "2026-08-31T10:00:00+08:00"),
            ("insufficient-ppp", "PPP", "2026-08-31T11:00:00+08:00"),
        ):
            self.add_reference(source_item_id, title, published_at)
        self.repository.upsert_source_facts([
            {"source_item_id": "insufficient-regular", "operator_raw": "Z", "view_count": 999, "is_pushed": 0},
            {"source_item_id": "insufficient-night", "operator_raw": "Z", "view_count": None, "is_pushed": 0},
            {"source_item_id": "insufficient-ppp", "operator_raw": "Z", "view_count": None, "is_pushed": 0},
        ])
        self.assign_morning("2026-08-31")
        for source_item_id, contribution_type in (
            ("insufficient-regular", "regular"),
            ("insufficient-night", "night"),
            ("insufficient-ppp", "ppp"),
        ):
            self.repository.update_newsflash(
                {
                    "source_item_id": source_item_id,
                    "patch": {"is_contribution": True, "contributor_person_key": "asher", "contribution_type": contribution_type},
                },
                actor_email="test@example.com",
            )

        result = self.repository.list_contributions({"week_start": "2026-08-31"})

        asher = next(group for group in result["groups"] if group["person_key"] == "asher")
        self.assertEqual(result["status"], "insufficient")
        self.assertEqual(result["baseline"]["average_views"], None)
        self.assertEqual({item["source_item_id"]: item["score"] for item in asher["items"]}, {
            "insufficient-regular": 0,
            "insufficient-night": 0.5,
            "insufficient-ppp": 0.5,
        })
        self.assertEqual(asher["total_score"], 1)

    def test_adjacent_shifts_use_real_boundary_for_same_person(self) -> None:
        self.add_reference("20", "Before", "2026-07-20T13:20:00+08:00")
        self.add_reference("21", "After", "2026-07-20T13:40:00+08:00")
        self.repository.upsert_source_facts([
            {"source_item_id": "20", "operator_raw": "Z", "view_count": 10, "is_pushed": 0},
            {"source_item_id": "21", "operator_raw": "Z", "view_count": 20, "is_pushed": 0},
        ])
        self.repository.save_day_mode({"date": "2026-07-20", "mode": "three"}, actor_email="test@example.com")
        for shift in ("morning", "middle"):
            self.repository.save_assignment(
                {"date": "2026-07-20", "shift_key": shift, "person_key": "zoey"},
                actor_email="test@example.com",
            )

        summary = self.repository.get_summary({"week_start": "2026-07-20"})
        rows = {row["shift_key"]: row for row in summary["rows"] if row["date"] == "2026-07-20" and row["person_key"] == "zoey"}
        self.assertEqual(rows["morning"]["published_count"], 1)
        self.assertEqual(rows["middle"]["published_count"], 1)

    def test_month_summary_includes_full_natural_weeks_and_manual_cross_month_week(self) -> None:
        self.repository.save_week_month(
            {"week_start": "2026-06-29", "report_month": "2026-07"},
            actor_email="test@example.com",
        )
        with connect_sqlite(self.path) as conn:
            dates, label, weeks = self.repository._period_dates(conn, {"report_month": "2026-07"})
        self.assertEqual(label, "2026-07")
        self.assertEqual(weeks, ["2026-06-29", "2026-07-06", "2026-07-13", "2026-07-20"])
        self.assertEqual(len(dates), 28)

    def test_monthly_contributions_aggregate_week_scores_and_known_views(self) -> None:
        references = [
            ("monthly-base-1", "Week one baseline", "2026-07-06T08:00:00+08:00"),
            ("monthly-contribution-1", "Week one contribution", "2026-07-06T09:00:00+08:00"),
            ("monthly-base-2", "Week two baseline", "2026-07-13T08:00:00+08:00"),
            ("monthly-contribution-2", "Week two contribution", "2026-07-13T09:00:00+08:00"),
        ]
        for values in references:
            self.add_reference(*values)
        self.repository.upsert_source_facts([
            {"source_item_id": "monthly-base-1", "operator_raw": None, "view_count": 100, "is_pushed": 1},
            {"source_item_id": "monthly-contribution-1", "operator_raw": "Z", "view_count": 100, "is_pushed": 0},
            {"source_item_id": "monthly-base-2", "operator_raw": None, "view_count": 100, "is_pushed": 1},
            {"source_item_id": "monthly-contribution-2", "operator_raw": "Z", "view_count": 300, "is_pushed": 0},
        ])
        self.assign_morning("2026-07-06")
        self.assign_morning("2026-07-13")
        for source_item_id in ("monthly-contribution-1", "monthly-contribution-2"):
            self.repository.update_newsflash(
                {
                    "source_item_id": source_item_id,
                    "patch": {"is_contribution": True, "contributor_person_key": "asher", "contribution_type": "regular"},
                },
                actor_email="test@example.com",
            )
        self.repository.save_week_month(
            {"week_start": "2026-06-29", "report_month": "2026-07"},
            actor_email="test@example.com",
        )

        result = self.repository.list_contributions_monthly({"report_month": "2026-07"})

        self.assertEqual(
            [week["week_start"] for week in result["weeks"]],
            ["2026-06-29", "2026-07-06", "2026-07-13", "2026-07-20"],
        )
        asher = next(person for person in result["people"] if person["person_key"] == "asher")
        weekly = {week["week_start"]: week for week in asher["weeks"]}
        self.assertEqual(weekly["2026-07-06"]["total_score"], 0.5)
        self.assertEqual(weekly["2026-07-13"]["total_score"], 1)
        self.assertEqual(asher["count"], 2)
        self.assertEqual(asher["total_views"], 400)
        self.assertEqual(asher["average_views"], 200)
        self.assertEqual(asher["total_score"], 1.5)

    def test_contribution_score_matches_four_ones_and_eight_halves_example(self) -> None:
        items = [
            {"base_score": 1.0, "high_view_bonus": 0.5} for _ in range(4)
        ] + [
            {"base_score": 0.5, "high_view_bonus": 0.0} for _ in range(8)
        ]
        base_total = sum(item["base_score"] for item in items)

        count, bonus = self.repository._apply_contribution_bonus_cap(items, base_total)

        self.assertEqual((count, bonus), (4, 2.0))
        self.assertEqual(min(base_total, 5 + bonus), 7.0)

    def test_contribution_score_allows_only_room_after_five_base_points(self) -> None:
        items = [
            {"base_score": 0.5, "high_view_bonus": 0.0} for _ in range(10)
        ] + [{"base_score": 1.0, "high_view_bonus": 0.5}]
        base_total = sum(item["base_score"] for item in items)

        count, bonus = self.repository._apply_contribution_bonus_cap(items, base_total)

        self.assertEqual(base_total, 6.0)
        self.assertEqual((count, bonus), (1, 0.5))
        self.assertEqual(min(base_total, 5 + bonus), 5.5)

    def test_xlsx_import_updates_existing_rows_and_skips_missing_ids(self) -> None:
        self.add_reference("30", "Old title", "2026-07-20T08:00:00+08:00")
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["ID", "标题", "操作人", "链接", "发布时间", "阅读量", "是否推送", "推送时间"])
        sheet.append([30, "New title", "南枳", "https://example.com/30", datetime(2026, 7, 20, 9, 0), 321, "是", datetime(2026, 7, 20, 9, 1)])
        sheet.append([31, "Missing", "Z", "https://example.com/31", datetime(2026, 7, 20, 10, 0), 100, "否", None])
        path = Path(self.temp_dir.name) / "input.xlsx"
        workbook.save(path)

        result = self.repository.import_xlsx(path, start_date=date(2026, 7, 20), end_date=date(2026, 7, 27))

        self.assertEqual(result["read"], 2)
        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["skipped"], 1)
        with connect_sqlite(self.path) as conn:
            reference = conn.execute("SELECT title FROM odaily_reference_items WHERE source_item_id='30'").fetchone()
            fact = conn.execute("SELECT * FROM newsflash_operation_facts WHERE source_item_id='30'").fetchone()
        self.assertEqual(reference["title"], "New title")
        self.assertEqual(fact["publisher_person_key"], "malvo")
        self.assertEqual(fact["view_count"], 321)
        self.assertEqual(fact["is_pushed"], 1)

    def test_xlsx_import_preserve_existing_skips_fact_and_reference_updates(self) -> None:
        self.add_reference("preserve", "Original title", "2026-07-20T08:00:00+08:00")
        self.repository.upsert_source_facts([
            {"source_item_id": "preserve", "operator_raw": "Z", "view_count": 111, "is_pushed": 0},
        ])
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["ID", "标题", "操作人", "链接", "发布时间", "阅读量", "是否推送", "推送时间"])
        sheet.append(["preserve", "New title", "南枳", "https://example.com/new", datetime(2026, 7, 20, 9, 0), 999, "是", None])
        path = Path(self.temp_dir.name) / "preserve.xlsx"
        workbook.save(path)

        result = self.repository.import_xlsx(
            path,
            start_date=date(2026, 7, 20),
            end_date=date(2026, 7, 27),
            preserve_existing=True,
        )

        self.assertEqual(result["matched"], 0)
        self.assertEqual(result["skipped_existing"], 1)
        with connect_sqlite(self.path) as conn:
            reference = conn.execute("SELECT title,source_url FROM odaily_reference_items WHERE source_item_id='preserve'").fetchone()
            fact = conn.execute("SELECT operator_raw,view_count,is_pushed FROM newsflash_operation_facts WHERE source_item_id='preserve'").fetchone()
        self.assertEqual(dict(reference), {"title": "Original title", "source_url": None})
        self.assertEqual(dict(fact), {"operator_raw": "Z", "view_count": 111, "is_pushed": 0})

    def test_xlsx_import_overwrites_existing_fact_by_default(self) -> None:
        self.add_reference("overwrite", "Original title", "2026-07-20T08:00:00+08:00")
        self.repository.upsert_source_facts([
            {"source_item_id": "overwrite", "operator_raw": "Z", "view_count": None, "is_pushed": None},
        ])
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["ID", "标题", "操作人", "链接", "发布时间", "阅读量", "是否推送", "推送时间"])
        sheet.append(["overwrite", "Updated title", "南枳", "https://example.com/updated", datetime(2026, 7, 20, 9, 0), 999, "是", None])
        path = Path(self.temp_dir.name) / "overwrite.xlsx"
        workbook.save(path)

        result = self.repository.import_xlsx(path, start_date=date(2026, 7, 20), end_date=date(2026, 7, 27))

        self.assertEqual(result["matched"], 1)
        with connect_sqlite(self.path) as conn:
            reference = conn.execute("SELECT title,source_url FROM odaily_reference_items WHERE source_item_id='overwrite'").fetchone()
            fact = conn.execute("SELECT operator_raw,view_count,is_pushed FROM newsflash_operation_facts WHERE source_item_id='overwrite'").fetchone()
        self.assertEqual(dict(reference), {"title": "Updated title", "source_url": "https://example.com/updated"})
        self.assertEqual(dict(fact), {"operator_raw": "南枳", "view_count": 999, "is_pushed": 1})

    def test_unmapped_human_is_counted_as_unassigned(self) -> None:
        self.add_reference("40", "Unknown", "2026-07-20T09:00:00+08:00")
        self.repository.upsert_source_facts([
            {"source_item_id": "40", "operator_raw": "Unknown Editor", "view_count": 50, "is_pushed": 0},
        ])
        summary = self.repository.get_summary({"week_start": "2026-07-20"})
        self.assertEqual(summary["unassigned_count"], 1)

    def assign_morning(self, duty_date: str, person_key: str = "zoey") -> None:
        self.repository.save_day_mode({"date": duty_date, "mode": "three"}, actor_email="test@example.com")
        self.repository.save_assignment(
            {"date": duty_date, "shift_key": "morning", "person_key": person_key},
            actor_email="test@example.com",
        )

    def test_quality_requires_known_pushed_views(self) -> None:
        self.add_reference("q0", "No view", "2026-08-03T09:00:00+08:00")
        self.repository.upsert_source_facts([
            {"source_item_id": "q0", "operator_raw": "Z", "view_count": None, "is_pushed": 1},
        ])

        result = self.repository.get_quality({"week_start": "2026-08-03"})

        self.assertEqual(result["status"], "insufficient")
        self.assertEqual(result["pushed_count"], 1)
        self.assertEqual(result["pushed_view_count"], 0)
        self.assertEqual(result["qualified_count"], 0)

    def test_quality_uses_strict_week_threshold_and_has_no_kpi_cap(self) -> None:
        references = [
            ("base-1", "Baseline one", "2026-08-10T08:00:00+08:00"),
            ("base-2", "Baseline two", "2026-08-10T08:10:00+08:00"),
            ("equal", "Exactly threshold", "2026-08-10T09:00:00+08:00"),
            ("unassigned", "No shift", "2026-08-11T10:00:00+08:00"),
        ] + [(f"winner-{index}", f"Above threshold {index}", "2026-08-10T10:00:00+08:00") for index in range(51)]
        for values in references:
            self.add_reference(*values)
        self.repository.upsert_source_facts([
            {"source_item_id": "base-1", "operator_raw": None, "view_count": 100, "is_pushed": 1},
            {"source_item_id": "base-2", "operator_raw": None, "view_count": 300, "is_pushed": 1},
            {"source_item_id": "equal", "operator_raw": "Z", "view_count": 300, "is_pushed": 0},
            {"source_item_id": "unassigned", "operator_raw": "Z", "view_count": 999, "is_pushed": 0},
        ] + [
            {"source_item_id": f"winner-{index}", "operator_raw": "Z", "view_count": 301, "is_pushed": 0}
            for index in range(51)
        ])
        self.assign_morning("2026-08-10")

        result = self.repository.get_quality({"week_start": "2026-08-10"})

        self.assertEqual(result["average_views"], 200)
        self.assertEqual(result["threshold_views"], 300)
        self.assertEqual(result["qualified_count"], 51)
        self.assertEqual(result["total_kpi"], 10.2)
        self.assertEqual(result["unassigned_count"], 1)
        zoey = next(group for group in result["groups"] if group["person_key"] == "zoey")
        self.assertEqual(len(zoey["qualified"]), 51)

    def test_quality_records_multiple_exclusions_and_competitor_tie_passes(self) -> None:
        for source_item_id, title, published_at in (
            ("base", "Baseline", "2026-08-17T08:00:00+08:00"),
            ("excluded", "Excluded", "2026-08-17T09:00:00+08:00"),
            ("tie", "Tie", "2026-08-17T10:00:00+08:00"),
            ("media", "Media covered", "2026-08-17T11:00:00+08:00"),
        ):
            self.add_reference(source_item_id, title, published_at)
        self.repository.upsert_source_facts([
            {"source_item_id": "base", "operator_raw": None, "view_count": 100, "is_pushed": 1},
            {"source_item_id": "excluded", "operator_raw": "Z", "view_count": 200, "is_pushed": 0},
            {"source_item_id": "tie", "operator_raw": "Z", "view_count": 201, "is_pushed": 0},
            {"source_item_id": "media", "operator_raw": "Z", "view_count": 202, "is_pushed": 0},
        ])
        self.assign_morning("2026-08-17")
        with connect_sqlite(self.path) as conn:
            conn.execute(
                "UPDATE odaily_reference_items SET raw_payload=?,content=? WHERE source_item_id='excluded'",
                (json.dumps({"sourceUrl": "https://twitter.com/LinChen91162689/status/1"}), "来自金十的消息"),
            )
            conn.execute("UPDATE odaily_reference_items SET source_url='https://markets.coindesk.com/story' WHERE source_item_id='media'")
            conn.execute("INSERT INTO x_capture_accounts(username,username_lower,enabled) VALUES ('LinChen91162689','linchen91162689',1)")
            conn.execute("UPDATE newsflash_operation_facts SET is_contribution=1,contributor_person_key='asher' WHERE source_item_id='excluded'")
            conn.commit()
        events = SQLiteCompetitorMonitorRepository(self.path)
        records = events.upsert_newsflash_items([
            NewsflashItem(source="blockbeats", source_item_id="b-ex", title="Excluded", content="x", published_at="2026-08-17T08:59:00+08:00"),
            NewsflashItem(source="odaily", source_item_id="excluded", title="Excluded", content="x", published_at="2026-08-17T09:00:00+08:00"),
        ])
        event_id = events.create_event_with_source(records[0])
        events.assign_item_to_event(EventAssignment(
            item_id=records[1].id, event_id=event_id, role="supporting", match_method="test",
            similarity=1.0, matched_item_id=records[0].id, ai_result={}, needs_review=False,
        ))
        tie_records = events.upsert_newsflash_items([
            NewsflashItem(source="blockbeats", source_item_id="b-tie", title="Tie", content="x", published_at="2026-08-17T10:00:00.900000+08:00"),
            NewsflashItem(source="odaily", source_item_id="tie", title="Tie", content="x", published_at="2026-08-17T10:00:00.100000+08:00"),
        ])
        tie_event_id = events.create_event_with_source(tie_records[0])
        events.assign_item_to_event(EventAssignment(
            item_id=tie_records[1].id, event_id=tie_event_id, role="supporting", match_method="test",
            similarity=1.0, matched_item_id=tie_records[0].id, ai_result={}, needs_review=False,
        ))

        result = self.repository.get_quality({"week_start": "2026-08-17"})

        zoey = next(group for group in result["groups"] if group["person_key"] == "zoey")
        excluded = next(item for item in zoey["excluded"] if item["source_item_id"] == "excluded")
        self.assertEqual(set(excluded["exclusion_reasons"]), {
            "contribution", "competitor_first", "regular_source", "automated_coverage", "jin10_content",
        })
        self.assertEqual([item["source_item_id"] for item in zoey["qualified"]], ["tie"])
        self.assertFalse(zoey["qualified"][0]["has_original_url"])
        media = next(item for item in zoey["excluded"] if item["source_item_id"] == "media")
        self.assertEqual(media["exclusion_reasons"], ["automated_coverage"])

    def test_quality_rule_snapshot_does_not_follow_later_monitor_changes(self) -> None:
        self.add_reference("snapshot-base", "Baseline", "2026-08-24T08:00:00+08:00")
        self.repository.upsert_source_facts([
            {"source_item_id": "snapshot-base", "operator_raw": None, "view_count": 100, "is_pushed": 1},
        ])
        with connect_sqlite(self.path) as conn:
            conn.execute("INSERT INTO x_capture_accounts(username,username_lower,enabled) VALUES ('Before','before',1)")
            conn.commit()
        before = self.repository.get_quality({"week_start": "2026-08-24"})
        with connect_sqlite(self.path) as conn:
            conn.execute("UPDATE x_capture_accounts SET enabled=0 WHERE username_lower='before'")
            conn.execute("INSERT INTO x_capture_accounts(username,username_lower,enabled) VALUES ('After','after',1)")
            conn.commit()
        after = self.repository.get_quality({"week_start": "2026-08-24"})

        self.assertEqual(before["rules"], after["rules"])
        self.assertIn("Before", after["rules"]["automated_x_accounts"])
        self.assertNotIn("After", after["rules"]["automated_x_accounts"])

    def test_quality_rule_snapshot_adds_new_fixed_keyword_groups(self) -> None:
        self.add_reference("snapshot-keywords", "Baseline", "2026-08-24T08:00:00+08:00")
        self.repository.upsert_source_facts([
            {"source_item_id": "snapshot-keywords", "operator_raw": None, "view_count": 100, "is_pushed": 1},
        ])
        initial = self.repository.get_quality({"week_start": "2026-08-24"})
        old_groups = [
            group for group in initial["rules"]["keyword_groups"]
            if group["key"] in {"btc_liquidation", "eth_liquidation", "sol_liquidation"}
        ]
        with connect_sqlite(self.path) as conn:
            conn.execute(
                "UPDATE newsflash_quality_week_rules SET rules_json=? WHERE week_start=?",
                (json.dumps({**initial["rules"], "keyword_groups": old_groups}), "2026-08-24"),
            )
            conn.commit()

        updated = self.repository.get_quality({"week_start": "2026-08-24"})

        self.assertEqual(
            [group["key"] for group in updated["rules"]["keyword_groups"]],
            [
                "btc_liquidation", "eth_liquidation", "sol_liquidation", "title_morning_brief",
                "title_noon_brief", "title_evening_brief", "content_sosovalue",
            ],
        )

    def test_quality_keyword_groups_and_manual_overrides(self) -> None:
        references = [
            ("override-base", "Baseline", "2026-08-31T08:00:00+08:00"),
            ("override-normal", "BTC 行情", "2026-08-31T09:00:00+08:00"),
            ("override-keyword", "BTC 发生爆仓", "2026-08-31T10:00:00+08:00"),
            ("override-title-morning", "早讯：市场动态", "2026-08-31T10:30:00+08:00"),
            ("override-title-noon", "午讯：市场动态", "2026-08-31T10:45:00+08:00"),
            ("override-title-evening", "晚讯：市场动态", "2026-08-31T11:00:00+08:00"),
            ("override-content-sosovalue", "市场动态", "2026-08-31T11:15:00+08:00"),
            ("override-content-morning", "市场动态", "2026-08-31T11:30:00+08:00"),
            ("override-title-sosovalue", "SoSoValue 市场数据", "2026-08-31T11:45:00+08:00"),
            ("override-low", "低浏览人工入选", "2026-08-31T11:00:00+08:00"),
            ("override-exclude", "人工排除", "2026-08-31T12:00:00+08:00"),
        ]
        for values in references:
            self.add_reference(*values)
        self.repository.upsert_source_facts([
            {"source_item_id": "override-base", "operator_raw": None, "view_count": 100, "is_pushed": 1},
            {"source_item_id": "override-normal", "operator_raw": "Z", "view_count": 200, "is_pushed": 0},
            {"source_item_id": "override-keyword", "operator_raw": "Z", "view_count": 200, "is_pushed": 0},
            {"source_item_id": "override-title-morning", "operator_raw": "Z", "view_count": 200, "is_pushed": 0},
            {"source_item_id": "override-title-noon", "operator_raw": "Z", "view_count": 200, "is_pushed": 0},
            {"source_item_id": "override-title-evening", "operator_raw": "Z", "view_count": 200, "is_pushed": 0},
            {"source_item_id": "override-content-sosovalue", "operator_raw": "Z", "view_count": 200, "is_pushed": 0},
            {"source_item_id": "override-content-morning", "operator_raw": "Z", "view_count": 200, "is_pushed": 0},
            {"source_item_id": "override-title-sosovalue", "operator_raw": "Z", "view_count": 200, "is_pushed": 0},
            {"source_item_id": "override-low", "operator_raw": "Z", "view_count": 50, "is_pushed": 0},
            {"source_item_id": "override-exclude", "operator_raw": "Z", "view_count": 201, "is_pushed": 0},
        ])
        self.assign_morning("2026-08-31")
        with connect_sqlite(self.path) as conn:
            conn.execute(
                "UPDATE odaily_reference_items SET content=? WHERE source_item_id='override-keyword'",
                ("BTC 市场出现爆仓",),
            )
            conn.execute(
                "UPDATE odaily_reference_items SET content=? WHERE source_item_id='override-content-sosovalue'",
                ("SoSoValue 数据",),
            )
            conn.execute(
                "UPDATE odaily_reference_items SET content=? WHERE source_item_id='override-content-morning'",
                ("早讯：市场动态",),
            )
            conn.execute(
                "UPDATE odaily_reference_items SET content=? WHERE source_item_id='override-title-sosovalue'",
                ("市场数据",),
            )
            conn.commit()
        self.repository.update_newsflash(
            {"source_item_id": "override-low", "patch": {"quality_override": "include"}},
            actor_email="test@example.com",
        )
        self.repository.update_newsflash(
            {"source_item_id": "override-exclude", "patch": {"quality_override": "exclude"}},
            actor_email="test@example.com",
        )

        result = self.repository.get_quality({"week_start": "2026-08-31"})

        self.assertEqual(
            [(group["key"], group["terms"]) for group in result["rules"]["keyword_groups"]],
            [
                ("btc_liquidation", ["BTC", "爆仓"]),
                ("eth_liquidation", ["ETH", "爆仓"]),
                ("sol_liquidation", ["SOL", "爆仓"]),
                ("title_morning_brief", ["早讯"]),
                ("title_noon_brief", ["午讯"]),
                ("title_evening_brief", ["晚讯"]),
                ("content_sosovalue", ["SoSoValue"]),
            ],
        )
        zoey = next(group for group in result["groups"] if group["person_key"] == "zoey")
        self.assertEqual(
            [item["source_item_id"] for item in zoey["qualified"]],
            ["override-title-sosovalue", "override-content-morning", "override-low", "override-normal"],
        )
        self.assertEqual(
            [item["source_item_id"] for item in zoey["excluded"]],
            [
                "override-exclude", "override-content-sosovalue", "override-title-evening", "override-title-noon",
                "override-title-morning", "override-keyword",
            ],
        )
        keyword = next(item for item in zoey["excluded"] if item["source_item_id"] == "override-keyword")
        self.assertEqual(keyword["exclusion_reasons"], ["keyword_btc_liquidation"])
        self.assertEqual(keyword["exclusion_reason_labels"], ["排除词：BTC + 爆仓"])
        title_morning = next(item for item in zoey["excluded"] if item["source_item_id"] == "override-title-morning")
        self.assertEqual(title_morning["exclusion_reason_labels"], ["排除词：早讯（标题）"])
        sosovalue = next(item for item in zoey["excluded"] if item["source_item_id"] == "override-content-sosovalue")
        self.assertEqual(sosovalue["exclusion_reason_labels"], ["排除词：SoSoValue（正文）"])
        manual = next(item for item in zoey["excluded"] if item["source_item_id"] == "override-exclude")
        self.assertEqual(manual["exclusion_reasons"], ["manual_exclude"])
        self.assertEqual(manual["exclusion_reason_labels"], ["人工排除"])
        low = next(item for item in zoey["qualified"] if item["source_item_id"] == "override-low")
        self.assertEqual(low["quality_override"], "include")
        self.assertEqual(result["total_kpi"], 0.8)
        listed = self.repository.list_newsflashes({"search": "低浏览人工入选"})
        self.assertEqual(listed["items"][0]["quality_override"], "include")

        with self.assertRaises(ValueError):
            self.repository.update_newsflash(
                {"source_item_id": "override-low", "patch": {"quality_override": "maybe"}},
                actor_email="test@example.com",
            )

    def test_quality_monthly_aggregates_complete_weeks(self) -> None:
        references = [
            ("monthly-quality-base-1", "Monthly quality baseline 1", "2026-08-03T08:00:00+08:00"),
            ("monthly-quality-winner-1", "Monthly quality winner 1", "2026-08-03T10:00:00+08:00"),
            ("monthly-quality-base-2", "Monthly quality baseline 2", "2026-08-10T08:00:00+08:00"),
            ("monthly-quality-winner-2", "Monthly quality winner 2", "2026-08-10T10:00:00+08:00"),
        ]
        for values in references:
            self.add_reference(*values)
        self.repository.upsert_source_facts([
            {"source_item_id": "monthly-quality-base-1", "operator_raw": None, "view_count": 100, "is_pushed": 1},
            {"source_item_id": "monthly-quality-winner-1", "operator_raw": "Z", "view_count": 200, "is_pushed": 0},
            {"source_item_id": "monthly-quality-base-2", "operator_raw": None, "view_count": 100, "is_pushed": 1},
            {"source_item_id": "monthly-quality-winner-2", "operator_raw": "Z", "view_count": 200, "is_pushed": 0},
        ])
        self.assign_morning("2026-08-03")
        self.assign_morning("2026-08-10")

        result = self.repository.list_quality_monthly({"report_month": "2026-08"})

        self.assertEqual(len(result["weeks"]), 4)
        self.assertEqual(result["qualified_count"], 2)
        self.assertEqual(result["excluded_count"], 0)
        self.assertEqual(result["total_kpi"], 0.4)
        zoey = next(person for person in result["people"] if person["person_key"] == "zoey")
        self.assertEqual(zoey["qualified_count"], 2)
        self.assertEqual(zoey["kpi"], 0.4)
        self.assertEqual([week["qualified_count"] for week in zoey["weeks"]], [1, 1, 0, 0])


class CompetitorEventSummaryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "odaily.sqlite"
        self.repository = SQLiteCompetitorMonitorRepository(self.path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_source_media_url_supports_panews_uuid(self) -> None:
        from packages.newsflash_operations import NewsflashOperationsRepository

        uuid_id = "01a2b628-9de4-7610-83d7-4823f4b79841"
        self.assertEqual(
            NewsflashOperationsRepository._source_media_url(
                "panews",
                uuid_id,
                source_url="https://x.com/PlatON_Network/status/2137060131942875578",
                raw_payload={},
            ),
            f"https://www.panewslab.com/zh/articles/{uuid_id}",
        )

    def test_missing_publish_time_does_not_win_and_exact_second_ties(self) -> None:
        items = [
            NewsflashItem(source="odaily", source_item_id="o1", title="Odaily", content="a", published_at="2026-07-20T10:00:00.100000+08:00", source_url=None, raw_payload={}, metadata={}),
            NewsflashItem(source="blockbeats", source_item_id="b1", title="Block", content="b", published_at="2026-07-20T10:00:00.900000+08:00", source_url=None, raw_payload={}, metadata={}),
            NewsflashItem(source="panews", source_item_id="p1", title="No time", content="c", published_at=None, source_url=None, raw_payload={}, metadata={}),
        ]
        records = self.repository.upsert_newsflash_items(items)
        event_id = self.repository.create_event_with_source(records[0])
        for record in records[1:]:
            self.repository.assign_item_to_event(EventAssignment(
                item_id=record.id,
                event_id=event_id,
                role="supporting",
                match_method="test",
                similarity=1.0,
                matched_item_id=records[0].id,
                needs_review=False,
                ai_result={},
            ))
        with connect_sqlite(self.path) as conn:
            event = conn.execute("SELECT * FROM newsflash_events WHERE event_id=?", (event_id,)).fetchone()
        self.assertEqual(json.loads(event["first_sources"]), ["blockbeats", "odaily"])
        self.assertEqual(event["representative_title"], "Odaily")
        self.assertTrue(event["first_published_at"].startswith("2026-07-20T02:00:00"))
        self.assertTrue(event["first_published_at"].endswith("+00:00"))

    def test_event_search_matches_source_item_titles(self) -> None:
        items = [
            NewsflashItem(
                source="jinse",
                source_item_id="j1",
                title="英伟达周三将发布业绩 分析师料营收增速继续领先大多数同行",
                content="英伟达将发布业绩。",
                published_at="2026-08-26T02:40:00+08:00",
            ),
            NewsflashItem(
                source="odaily",
                source_item_id="o1",
                title="美股盘前要闻一览：英伟达Q2财报今夜来袭",
                content="英伟达Q2财报今夜来袭。",
                published_at="2026-08-26T20:24:00+08:00",
            ),
        ]
        records = self.repository.upsert_newsflash_items(items)
        event_id = self.repository.create_event_with_source(records[0])
        self.repository.assign_item_to_event(EventAssignment(
            item_id=records[1].id,
            event_id=event_id,
            role="supporting",
            match_method="test",
            similarity=1.0,
            matched_item_id=records[0].id,
            needs_review=False,
            ai_result={},
        ))

        result = NewsflashOperationsRepository(self.path).list_events({"search": "美股盘前要闻一览"})

        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["event_id"], event_id)

    def test_event_sources_expose_media_url_separately_from_external_original(self) -> None:
        external_url = "https://www.bitunix.com/news/bitunix-analyst"
        media_url = "https://m.theblockbeats.info/flash/364350"
        item = NewsflashItem(
            source="blockbeats",
            source_item_id="364350",
            title="Bitunix分析师：非农只是第一道考验",
            content="内容",
            published_at="2026-09-04T08:49:00+00:00",
            source_url=external_url,
            raw_payload={"link": media_url},
            metadata={},
        )
        records = self.repository.upsert_newsflash_items([item])
        self.repository.create_event_with_source(records[0])

        result = NewsflashOperationsRepository(self.path).list_events({})
        source = result["items"][0]["sources"][0]
        self.assertEqual(source["source_url"], external_url)
        self.assertEqual(source["media_url"], media_url)

    def test_odaily_exclusion_is_removed_from_events_but_retained_for_pipeline(self) -> None:
        class Matcher:
            def is_excluded(self, **kwargs):
                return True

        worker = CompetitorMonitorWorker.__new__(CompetitorMonitorWorker)
        worker.exclusion_matcher = Matcher()
        item = NewsflashItem(source="odaily", source_item_id="excluded", title="Excluded", content="body")
        included, excluded = worker._split_event_items([item])
        self.assertEqual(included, [])
        self.assertEqual(excluded, [item])
        self.assertEqual(worker._exclude_pipeline_items([item]), [item])


if __name__ == "__main__":
    unittest.main()
