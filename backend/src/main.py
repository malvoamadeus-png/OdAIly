from __future__ import annotations

import asyncio
import argparse
import json
import os
import sys
import traceback
from datetime import UTC, date, datetime
from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from packages.common.config import (  # noqa: E402
    load_external_media_alert_settings,
    load_auditor_settings,
    load_competitor_monitor_settings,
    load_gate_settings,
    load_local_pipeline_settings,
    load_pipeline_supervisor_settings,
    load_settings,
    load_telegram_discovery_settings,
    load_whale_watch_settings,
    load_writer3_settings,
    load_x_capture_worker_settings,
    load_x_processing_settings,
)
from packages.common.paths import ensure_runtime_dirs, get_paths  # noqa: E402
from packages.common.time_utils import SHANGHAI_TZ  # noqa: E402
from packages.x_processing.publisher_config import load_publisher_rule_config, save_publisher_rule_config  # noqa: E402


SCHEDULED_TASK_IDS = ("gate-tradfi", "us-market", "okx-stock-brief")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="OdAIly content publishing worker.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_common(command_parser: argparse.ArgumentParser) -> None:
        command_parser.add_argument("--config", help="Path to task config JSON.")

    run_once = subparsers.add_parser("run-once", help="Generate one content brief.")
    add_common(run_once)
    run_once.add_argument("--task", choices=SCHEDULED_TASK_IDS, default="us-market")
    run_once.add_argument("--kind", required=True)
    run_once.add_argument("--dry-run", action="store_true", help="Do not call the Push Data API.")
    run_once.add_argument("--send", action="store_true", help="Call the Push Data API even if config uses dry_run.")
    run_once.add_argument("--force", action="store_true", help="Run even when the schedule calendar would skip.")

    worker = subparsers.add_parser("run-worker", help="Run the scheduled worker.")
    add_common(worker)

    x_init_db = subparsers.add_parser("x-init-db", help="Initialize X capture SQLite tables.")

    console_grant_admin = subparsers.add_parser(
        "console-grant-admin",
        help="Grant one email access to the local SQLite console.",
    )
    console_grant_admin.add_argument("--email", required=True, help="Admin email address.")

    console_revoke_admin = subparsers.add_parser(
        "console-revoke-admin",
        help="Revoke one email from the local SQLite console.",
    )
    console_revoke_admin.add_argument("--email", required=True, help="Admin email address.")

    console_list_admins = subparsers.add_parser(
        "console-list-admins",
        help="List console admin emails from local SQLite.",
    )

    editor_plugin_init = subparsers.add_parser(
        "editor-plugin-init-db",
        help="Initialize editor plugin SQLite tables.",
    )

    editor_plugin_grant = subparsers.add_parser(
        "editor-plugin-grant-user",
        help="Grant one email access to the editor plugin.",
    )
    editor_plugin_grant.add_argument("--email", required=True, help="Editor email address.")
    editor_plugin_grant.add_argument("--display-name", help="Optional display name shown in the plugin.")

    editor_plugin_revoke = subparsers.add_parser(
        "editor-plugin-revoke-user",
        help="Revoke one email from the editor plugin whitelist.",
    )
    editor_plugin_revoke.add_argument("--email", required=True, help="Editor email address.")

    editor_plugin_list = subparsers.add_parser(
        "editor-plugin-list-users",
        help="List editor plugin whitelist emails from local SQLite.",
    )

    editor_plugin_api = subparsers.add_parser(
        "editor-plugin-api-server",
        help="Run the editor plugin news generation HTTP server.",
    )
    editor_plugin_api.add_argument("--host", help="Bind host. Defaults to EDITOR_PLUGIN_API_HOST or 127.0.0.1.")
    editor_plugin_api.add_argument("--port", type=int, help="Bind port. Defaults to EDITOR_PLUGIN_API_PORT or 8765.")

    x_agent_feed_api = subparsers.add_parser("x-agent-feed-api-server", help="Run the private X Agent extension feed API.")
    x_agent_feed_api.add_argument("--host", default="127.0.0.1")
    x_agent_feed_api.add_argument("--port", type=int, default=8766)

    editor_plugin_local_feed_status = subparsers.add_parser(
        "editor-plugin-local-feed-status",
        help="Print local editor plugin feed store diagnostics using only local storage.",
    )
    editor_plugin_local_feed_status.add_argument(
        "--max-age-hours",
        type=int,
        default=None,
        help="Recent feed window for lane/kind counts. Defaults to EDITOR_PLUGIN_LOCAL_FEED_MAX_AGE_HOURS or 2.",
    )

    local_pipeline = subparsers.add_parser(
        "local-pipeline-server",
        help="Run the local SQLite-backed content pipeline server.",
    )
    local_pipeline.add_argument("--host", default="127.0.0.1", help="Bind host. Defaults to 127.0.0.1.")
    local_pipeline.add_argument("--port", type=int, default=8776, help="Bind port. Defaults to 8776.")

    local_classifier = subparsers.add_parser(
        "local-classifier-server",
        help="Run the shared local distilled ONNX classifier loopback server.",
    )
    local_classifier.add_argument("--host", default="127.0.0.1", help="Bind host. Defaults to 127.0.0.1.")
    local_classifier.add_argument("--port", type=int, default=8788, help="Bind port. Defaults to 8788.")
    local_classifier.add_argument("--model-dir", default=None, help="Override ODAILY_LOCAL_MODEL_DIR.")
    local_classifier.add_argument("--threads", type=int, default=2, help="ONNX intra-op CPU threads. Defaults to 2.")

    equity_jury = subparsers.add_parser(
        "equity-jury-server",
        help="Run the local 3-model ONNX equity news jury loopback server.",
    )
    equity_jury.add_argument("--host", default="127.0.0.1", help="Bind host. Defaults to 127.0.0.1.")
    equity_jury.add_argument("--port", type=int, default=8789, help="Bind port. Defaults to 8789.")
    equity_jury.add_argument("--model-dir", default=None, help="Override ODAILY_EQUITY_JURY_MODEL_DIR.")
    equity_jury.add_argument("--threads", type=int, default=2, help="ONNX intra-op CPU threads. Defaults to 2.")

    self_upgrade_replay = subparsers.add_parser(
        "ai-text-self-upgrade-replay",
        help="Replay text and fact review cases inside an explicit ISO 8601 time window.",
    )
    self_upgrade_replay.add_argument("--since", required=True, help="Inclusive reviewer completion timestamp.")
    self_upgrade_replay.add_argument("--until", required=True, help="Exclusive reviewer completion timestamp.")

    local_pipeline_skip = subparsers.add_parser(
        "local-pipeline-skip-legacy",
        help="Mark pre-cutover unfinished DB tasks as legacy_skipped.",
    )
    local_pipeline_skip.add_argument("--execute", action="store_true", help="Actually update tasks. Defaults to dry-run.")

    local_pipeline_exhaust = subparsers.add_parser(
        "local-pipeline-exhaust",
        help="Mark over-limit local pipeline jobs as exhausted. Defaults to dry-run.",
    )
    local_pipeline_exhaust.add_argument("--execute", action="store_true", help="Actually update queue rows. Omit for dry-run.")

    x_worker = subparsers.add_parser("x-capture-worker", help="Run the X capture worker.")
    x_worker.add_argument("--once", action="store_true", help="Run one capture pass and exit.")
    subparsers.add_parser("telegram-channels-worker", help="Listen to configured Telegram channels.")

    hottopic_worker = subparsers.add_parser("hottopic-worker", help="Run the independent HotTopic X collector.")
    hottopic_worker.add_argument("--once", action="store_true", help="Run one collection pass and exit.")
    hottopic_worker.add_argument("--database", help="Override the HotTopic SQLite path.")
    hottopic_worker.add_argument("--seed", action="store_true", help="Seed the tracked initial account list when the database is empty.")
    hottopic_worker.add_argument("--model", help="Optional model used to write visible topic briefs.")
    hottopic_worker.add_argument("--workers", type=int, default=8, help="Maximum concurrent profile polls.")

    investment_leads_worker = subparsers.add_parser(
        "x-agent-investment-leads-worker",
        help="Run the independent X Agent investment-leads analyzer.",
    )
    investment_leads_worker.add_argument("--once", action="store_true", help="Process one bounded queue pass and exit.")
    investment_leads_worker.add_argument("--database", help="Override the shared HotTopic/X Agent SQLite path.")

    x_agent_import = subparsers.add_parser(
        "x-agent-import-screening",
        help="Import a local X Agent screening report into the independent shared account directory.",
    )
    x_agent_import.add_argument("--report", required=True, help="Local JSON report produced by x_agent_local_screen.py.")
    x_agent_import.add_argument("--database", help="Override the shared HotTopic/X Agent SQLite path.")
    x_agent_import.add_argument(
        "--apply-suggestions",
        action="store_true",
        help="Also apply initial market/project suggestions to accounts that already exist. Explicit only.",
    )

    x_agent_retry = subparsers.add_parser("x-agent-retry-failed", help="Requeue bounded failed X Agent analysis jobs.")
    x_agent_retry.add_argument("--database", help="Override the shared HotTopic/X Agent SQLite path.")
    x_agent_retry.add_argument("--module", choices=("market_sentiment", "project_promotion"))
    x_agent_retry.add_argument("--limit", type=int, default=100)

    x_agent_backfill = subparsers.add_parser(
        "x-agent-backfill",
        help="Queue a bounded replay of existing enabled X Agent inbox rows. Defaults to dry-run.",
    )
    x_agent_backfill.add_argument("--database", help="Override the shared HotTopic/X Agent SQLite path.")
    x_agent_backfill.add_argument("--module", choices=("market_sentiment", "project_promotion"), required=True)
    x_agent_backfill.add_argument("--since", required=True, help="Inclusive inbox collection timestamp in ISO 8601 format.")
    x_agent_backfill.add_argument("--limit", type=int, default=100, help="Maximum jobs to enqueue; capped at 500.")
    x_agent_backfill.add_argument("--apply", action="store_true", help="Insert pending jobs. Omit for dry-run.")

    x_agent_audit = subparsers.add_parser(
        "x-agent-account-audit",
        help="Audit low-efficiency X Agent accounts (<1% hot-topic ratio & 0 investment leads) using stored posts.",
    )
    x_agent_audit.add_argument("--database", help="Override the shared HotTopic/X Agent SQLite path.")
    x_agent_audit.add_argument("--force", action="store_true", help="Re-audit accounts even if audited within 7 days.")
    x_agent_audit.add_argument("--limit", type=int, help="Optional maximum accounts to process in this run.")

    subparsers.add_parser("binance-square-init-db", help="Initialize Binance Square monitoring tables.")
    binance_square_worker = subparsers.add_parser(
        "binance-square-worker", help="Run the experimental Binance Square account monitor."
    )
    binance_square_worker.add_argument("--once", action="store_true", help="Run one capture pass and exit.")

    non_mainstream_init = subparsers.add_parser(
        "non-mainstream-media-init-db",
        help="Initialize non-mainstream media SQLite tables.",
    )

    non_mainstream_worker = subparsers.add_parser(
        "non-mainstream-media-worker",
        help="Run the non-mainstream media capture worker.",
    )
    non_mainstream_worker.add_argument("--once", action="store_true", help="Run one capture pass and exit.")

    telegram_discovery_worker = subparsers.add_parser(
        "telegram-discovery-worker",
        help="Run the Telegram-first non-mainstream media discovery worker.",
    )

    external_alert_init = subparsers.add_parser(
        "external-media-alert-init-db",
        help="Initialize external media alert SQLite tables.",
    )

    external_alert_worker = subparsers.add_parser(
        "external-media-alert-worker",
        help="Run the external media alert worker.",
    )
    external_alert_worker.add_argument(
        "--stage",
        choices=["domain_judge", "search", "notify"],
        required=True,
    )
    external_alert_worker.add_argument("--once", action="store_true", help="Process one available task and exit.")

    external_alert_fetcher = subparsers.add_parser(
        "external-media-alert-fetcher",
        help="Run the external media newsflash fetcher.",
    )
    external_alert_fetcher.add_argument("--once", action="store_true", help="Run one fetch pass and exit.")

    jin10_init = subparsers.add_parser("jin10-init-db", help="Initialize Jin10 monitor SQLite tables.")

    jin10_worker = subparsers.add_parser("jin10-monitor-worker", help="Run Jin10 newsflash monitor.")
    jin10_worker.add_argument("--once", action="store_true", help="Run one Jin10 monitor pass and exit.")

    x_process_init = subparsers.add_parser("x-process-init-db", help="Initialize X processing SQLite tables.")
    x_process_init.add_argument(
        "--skip-clear-pending",
        action="store_true",
        help="Do not delete existing X pending tasks during initialization.",
    )

    x_process_prompt_migration = subparsers.add_parser(
        "x-process-publish-prompt-version",
        help="Append the X Article writer rules to the active Prompt and publish one new version.",
    )
    x_process_prompt_migration.add_argument(
        "--template-key",
        choices=["x_regular_writer"],
        required=True,
        help="Prompt template to migrate.",
    )

    subparsers.add_parser(
        "x-process-publish-chain-title-policy",
        help="Publish chain operation subject retention and position feature-mode threshold rules.",
    )

    subparsers.add_parser(
        "publisher-init-config",
        help="Create the default local publisher rule config if it does not exist.",
    )

    x_process_worker = subparsers.add_parser("x-process-worker", help="Run an X processing stage worker.")
    x_process_worker.add_argument(
        "--stage",
        choices=["judge", "judge_crypto", "judge_ai", "judge_jin10", "search", "write", "format_publish", "publish"],
        required=True,
    )
    x_process_worker.add_argument("--once", action="store_true", help="Process one available task and exit.")

    competitor_init = subparsers.add_parser("competitor-init-db", help="Initialize competitor monitor/searcher SQLite tables.")

    competitor_prune = subparsers.add_parser("competitor-prune-excluded-events", help="Remove excluded newsflash items from event analysis.")

    competitor_prune_orphans = subparsers.add_parser(
        "competitor-prune-orphan-events",
        help="Delete newsflash events that have no linked source items.",
    )

    competitor_repair_time = subparsers.add_parser(
        "competitor-repair-newsflash-time",
        help="Normalize newsflash published_at values, including the PANews correction.",
    )
    competitor_repair_time.add_argument(
        "--source",
        choices=["panews", "blockbeats", "jinse", "odaily"],
        help="Only repair one source; omitted repairs all supported sources.",
    )
    competitor_repair_time.add_argument(
        "--since",
        help="Inclusive Beijing date boundary, YYYY-MM-DD.",
    )
    competitor_repair_time.add_argument(
        "--until",
        help="Exclusive Beijing date boundary, YYYY-MM-DD.",
    )

    competitor_worker = subparsers.add_parser("competitor-monitor-worker", help="Run competitor/Odaily newsflash capture.")
    competitor_worker.add_argument("--once", action="store_true", help="Run one competitor capture pass and exit.")

    subparsers.add_parser("newsflash-ops-init-db", help="Initialize newsflash operations SQLite tables.")
    newsflash_import = subparsers.add_parser("newsflash-ops-import-xlsx", help="Import one confirmed Odaily XLSX date range into existing newsflash rows.")
    newsflash_import.add_argument("--path", required=True, help="Path to the Odaily XLSX export.")
    newsflash_import.add_argument("--start-date", required=True, help="Inclusive Beijing date, YYYY-MM-DD.")
    newsflash_import.add_argument("--end-date", required=True, help="Exclusive Beijing date, YYYY-MM-DD.")
    newsflash_import.add_argument(
        "--preserve-existing",
        action="store_true",
        help="Skip existing operation facts and do not update existing reference rows.",
    )
    subparsers.add_parser("newsflash-ops-seed-confirmed-week", help="Seed the confirmed 2026-07-20 duty schedule and July reporting assignment.")

    hl_news = subparsers.add_parser("hyperliquid-news", help="Hyperliquid structured news collection and production flow (server only).")
    hl_actions = hl_news.add_subparsers(dest="hyperliquid_action", required=True)
    hl_actions.add_parser("init", help="Initialize evidence tables and dedicated writer prompt.")
    hl_actions.add_parser("enable-account-profit", help="Enable only account-profit production with a persistent launch cutoff.")
    hl_actions.add_parser("enable-account-loss", help="Add account total loss to the shared account monitor; preserve profit launch cutoff.")
    hl_actions.add_parser("enable-seven-scenarios", help="Compatibility alias for enable-approved-scenarios.")
    hl_actions.add_parser("enable-approved-scenarios", help="Enable all approved Hyperliquid production scenarios.")
    hl_actions.add_parser("prune-tested-cases", help="Remove approved production directions from the pre-launch test dataset.")
    hl_run = hl_actions.add_parser("run-account-profit", help="Run enabled Hyperliquid scenarios; backend drafts only.")
    hl_run.add_argument("--once", action="store_true")
    hl_run.add_argument("--addresses-per-pass", type=int, default=10)
    hl_prompt = hl_actions.add_parser("activate-prompt", help="Activate dedicated writer file as a new version; preserve previous versions.")
    hl_prompt.add_argument("--template-key", default="hyperliquid_writer",
                           help="Hyperliquid writer prompt key; defaults to hyperliquid_writer.")
    hl_preview = hl_actions.add_parser("preview", help="Rewrite saved evidence for console review without publishing.")
    hl_preview.add_argument("--task-ids", type=int, nargs="+", required=True)
    hl_account_test = hl_actions.add_parser("enrich-account-test-cases", help="Enrich test actions using historical official portfolio PnL before the action.")
    hl_account_test.add_argument("--limit", type=int, default=20)
    hl_replay = hl_actions.add_parser("replay-cached-test-cases", help="Replay cached test history without querying or publishing.")
    hl_replay.add_argument("--reset", action="store_true", help="Clear existing test cases and text previews before replay.")
    hl_test_preview = hl_actions.add_parser("preview-test-cases", help="Generate representative isolated test copy without publishing.")
    hl_test_preview.add_argument("--limit", type=int, default=30)
    hl_test_preview.add_argument("--repository-template", action="store_true", help="Preview with the checked-out Hyperliquid template without activating it.")
    hl_mine = hl_actions.add_parser("mine-test-cases", help="Mine historical real-address cases for pre-launch review only.")
    hl_mine.add_argument("--address-limit", type=int, default=40)
    hl_mine.add_argument("--per-side", type=int, default=12)
    hl_mine.add_argument("--addresses", nargs="+", help="Optional exact real-address test seeds.")
    hl_mine.add_argument("--coins", nargs="+", help="Optional exact markets whose recent trades add address seeds.")
    hl_mine.add_argument("--threshold-profile", choices=("standard", "low-10", "low-20"), default="standard",
                         help="Experimental test-only thresholds for floating PnL and liquidation distance.")
    hl_collect = hl_actions.add_parser("collect", help="One bounded public-data collection pass; no writing/pushing.")
    hl_collect.add_argument("--addresses-per-pass", type=int, default=6)
    hl_collect.add_argument("--leaderboard-seeds", type=int, default=2)
    hl_collect.add_argument("--markets-per-discovery", type=int, default=3)
    hl_collect.add_argument("--market-cap-mapping", help="JSON exact contract-to-CoinGecko-ID mapping.")
    hl_dispatch = hl_actions.add_parser("dispatch", help="Enqueue a limited batch; always backend-only.")
    hl_dispatch.add_argument("--limit", type=int, default=3)
    hl_naming = hl_actions.add_parser("run-naming", help="Review Hyperliquid address names independently of monitoring.")
    hl_naming.add_argument("--once", action="store_true", help="Run one bounded naming pass and exit.")
    hl_naming.add_argument("--batch-size", type=int, default=4, help="Maximum addresses claimed per pass.")
    hl_naming.add_argument("--interval-seconds", type=int, default=30, help="Delay between naming passes.")
    hl_dispatch.add_argument("--event-keys", nargs="+")
    hl_status = hl_actions.add_parser("status", help="Read evidence and writing/push state.")
    hl_status.add_argument("--page", type=int, default=0)

    whale_watch_init = subparsers.add_parser("whale-watch-init-db", help="Initialize whale watch SQLite tables.")

    whale_watch_worker = subparsers.add_parser("whale-watch-worker", help="Run whale onchain activity monitor.")
    whale_watch_worker.add_argument("--once", action="store_true", help="Run one whale watch pass and exit.")

    whale_watch_list_addresses = subparsers.add_parser(
        "whale-watch-list-addresses",
        help="List whale onchain addresses for audit or cleanup.",
    )
    whale_watch_list_addresses.add_argument(
        "--created-since-hours",
        type=int,
        help="Only show addresses created within the last N hours.",
    )
    whale_watch_list_addresses.add_argument(
        "--include-disabled",
        action="store_true",
        help="Include disabled addresses. Default only shows enabled rows when no time filter is given.",
    )

    whale_watch_delete_addresses = subparsers.add_parser(
        "whale-watch-delete-addresses",
        help="Delete whale onchain addresses by id or recent creation window. Defaults to dry-run.",
    )
    whale_watch_delete_addresses.add_argument(
        "--ids",
        nargs="+",
        type=int,
        help="Explicit address ids to delete.",
    )
    whale_watch_delete_addresses.add_argument(
        "--created-since-hours",
        type=int,
        help="Delete addresses created within the last N hours.",
    )
    whale_watch_delete_addresses.add_argument(
        "--execute",
        action="store_true",
        help="Actually delete rows. Omit for dry-run.",
    )

    supervisor = subparsers.add_parser("pipeline-supervisor", help="Run pipeline health checks and Telegram alerts.")
    supervisor.add_argument("--once", action="store_true", help="Run one supervisor pass and exit.")

    telegram_test = subparsers.add_parser("telegram-test", help="Send a Telegram test message.")
    telegram_test.add_argument("--text", default="OdAIly Telegram topic test", help="Message text to send.")
    telegram_test.add_argument("--message-thread-id", help="Telegram forum topic message_thread_id.")

    telegram_topic = subparsers.add_parser("telegram-create-topic", help="Create a Telegram forum topic and print message_thread_id.")
    telegram_topic.add_argument("--name", default="系统告警", help="Telegram forum topic name.")

    writer3_init = subparsers.add_parser("writer3-init-db", help="Initialize Writer3 SQLite tables.")

    writer3_backfill = subparsers.add_parser("writer3-backfill-odaily", help="Backfill Odaily references for Writer3.")
    writer3_backfill.add_argument("--days", type=int, default=90)

    writer3_sync = subparsers.add_parser("writer3-sync-index", help="Sync Writer3 local Odaily index from local SQLite.")
    writer3_sync.add_argument("--days", type=int, default=90)

    writer3_worker = subparsers.add_parser("writer3-worker", help="Run Writer3 Telegram topic worker.")
    writer3_worker.add_argument("--once", action="store_true", help="Process one Writer3 task and exit.")

    subparsers.add_parser(
        "business-telegram-worker",
        help="Run the business Telegram group intake and newsflash worker.",
    )

    business_tg_login = subparsers.add_parser(
        "business-telegram-login-telethon",
        help="Interactively authorize the dedicated Telethon session used for business article replies.",
    )
    business_tg_login.add_argument("--session", help="Override BUSINESS_NEWS_TELETHON_SESSION_PATH.")
    business_tg_login.add_argument("--proxy", help="Override BUSINESS_NEWS_TELETHON_PROXY.")

    writer3_reset = subparsers.add_parser("writer3-reset-task", help="Reset one Writer3 task for retry.")
    writer3_reset.add_argument("--task-id", type=int, required=True)

    auditor_init = subparsers.add_parser("auditor-init-db", help="Initialize Auditor SQLite tables.")

    auditor_worker = subparsers.add_parser("auditor-worker", help="Run Odaily published-news auditor worker.")
    auditor_worker.add_argument("--once", action="store_true", help="Process one auditor task and exit.")

    fact_worker = subparsers.add_parser("fact-auditor-worker", help="Review published news facts asynchronously.")
    fact_worker.add_argument("--once", action="store_true")
    post_dedup = subparsers.add_parser("post-dedup-worker", help="Check published editorial newsflashes for duplicates.")
    post_dedup.add_argument("--once", action="store_true")
    fact_case = subparsers.add_parser("fact-auditor-case", help="Review an offline JSON case without reading/writing product state.")
    fact_case.add_argument("--input", required=True, help="JSON file containing title, content, original_text, original_url.")
    fact_case.add_argument("--output", help="Write complete review evidence to this JSON file.")
    fact_retry = subparsers.add_parser("fact-auditor-retry", help="Explicitly retry a current fact review after restoring dependencies.")
    fact_retry.add_argument("--check-id", required=True, type=int)

    writing_review_report = subparsers.add_parser(
        "writing-review-report",
        help="Review AI-written titles and bodies from a recent local SQLite window and write a Markdown report.",
    )
    writing_review_report.add_argument(
        "--hours",
        type=float,
        default=12.0,
        help="Lookback window in hours. Defaults to 12.",
    )
    writing_review_report.add_argument(
        "--path",
        help="Override ODAILY_SQLITE_PATH for this read-only report.",
    )
    writing_review_report.add_argument(
        "--output-dir",
        help="Directory for the Markdown and JSON reports. Defaults to data/exports/writing_review.",
    )
    writing_review_report.add_argument(
        "--limit",
        type=int,
        help="Review at most this many newest writing outputs.",
    )
    writing_review_report.add_argument(
        "--model",
        help="Override WRITING_REVIEW_MODEL or the configured AUDITOR_MODEL for this run.",
    )

    maintenance_cleanup = subparsers.add_parser(
        "maintenance-cleanup",
        help="Clean old runtime logs and editor feedback. Defaults to dry-run.",
    )
    maintenance_cleanup.add_argument("--execute", action="store_true", help="Actually delete/update rows. Omit for dry-run.")
    maintenance_cleanup.add_argument("--retention-days", type=int, default=7, help="Runtime log retention in days.")
    maintenance_cleanup.add_argument("--feedback-retention-days", type=int, default=90, help="Editor feedback retention in days.")
    maintenance_cleanup.add_argument(
        "--completed-field-retention-days",
        type=int,
        default=7,
        help="Compatibility option; verified business payload retention is managed by the information projector.",
    )

    search_cache_maintenance = subparsers.add_parser(
        "search-cache-maintenance",
        help="Prune and optionally compact the local embedding search cache. Defaults to dry-run.",
    )
    search_cache_maintenance.add_argument("--path", help="Override the configured searcher SQLite path.")
    search_cache_maintenance.add_argument("--execute", action="store_true", help="Delete stale cache rows and convert vectors.")
    search_cache_maintenance.add_argument(
        "--compact",
        action="store_true",
        help="Checkpoint and VACUUM after cleanup. Requires --execute and temporary free disk space.",
    )
    storage_backup = subparsers.add_parser(
        "storage-backup",
        help="Create and integrity-check online backups of the active SQLite databases.",
    )
    storage_backup.add_argument("--destination", type=Path, required=True)
    storage_import = subparsers.add_parser(
        "storage-import-legacy",
        help="One-time import from the frozen legacy database into the SQLite primary database.",
    )
    storage_import.add_argument("--execute", action="store_true", help="Perform the import; otherwise print source/destination counts.")
    storage_import.add_argument("--truncate", action="store_true", help="Clear each destination table before importing it.")
    storage_import.add_argument("--batch-size", type=int, default=1000)
    storage_import.add_argument(
        "--sample-rows-per-table",
        type=int,
        help="Import at most this many rows per table for schema/type validation; never use for cutover.",
    )
    search_cache_maintenance.add_argument("--short-retention-days", type=int, default=2)
    search_cache_maintenance.add_argument("--reference-retention-days", type=int, default=8)

    gate_market = subparsers.add_parser(
        "gate-market",
        help="Manage or run the standalone Gate market broadcast module.",
    )
    gate_market_subparsers = gate_market.add_subparsers(dest="gate_market_action", required=True)
    gate_market_subparsers.add_parser("init-db", help="Initialize the local Gate market SQLite database.")
    gate_market_subparsers.add_parser("status", help="Print current Gate market configuration and state.")
    gate_market_run = gate_market_subparsers.add_parser("run", help="Run the Gate market worker.")
    gate_market_run.add_argument("--once", action="store_true", help="Run one polling cycle and exit.")
    gate_market_mode = gate_market_subparsers.add_parser("set-mode", help="Set backend or live publishing mode.")
    gate_market_mode.add_argument("mode", choices=["backend", "live"])
    gate_market_threshold = gate_market_subparsers.add_parser(
        "set-threshold",
        help="Set one symbol threshold and reset that symbol's runtime state.",
    )
    gate_market_threshold.add_argument("symbol")
    gate_market_threshold.add_argument("threshold")
    gate_market_backtest = gate_market_subparsers.add_parser(
        "backtest",
        help="Replay historical one-minute closes using current SQLite thresholds.",
    )
    gate_market_backtest.add_argument("--days", type=int, default=90)

    stock_market = subparsers.add_parser(
        "stock-market",
        help="Manage or run the standalone Binance stock market broadcast module.",
    )
    stock_market_subparsers = stock_market.add_subparsers(dest="stock_market_action", required=True)
    stock_market_subparsers.add_parser("init-db", help="Initialize the local stock market SQLite database.")
    stock_market_subparsers.add_parser("status", help="Print stock market worker and quote state.")
    stock_market_run = stock_market_subparsers.add_parser("run", help="Run the Binance stock market worker.")
    stock_market_run.add_argument("--once", action="store_true", help="Run one polling cycle and exit.")

    macro_newsflash = subparsers.add_parser(
        "macro-newsflash",
        help="Run or inspect the US macroeconomic data newsflash worker.",
    )
    macro_newsflash_subparsers = macro_newsflash.add_subparsers(dest="macro_newsflash_action", required=True)
    macro_newsflash_subparsers.add_parser("init-db", help="Initialize the macro newsflash SQLite database.")
    macro_newsflash_subparsers.add_parser("status", help="Print macro observations and delivery state.")
    macro_newsflash_run = macro_newsflash_subparsers.add_parser("run", help="Poll official-source series and queue new releases.")
    macro_newsflash_run.add_argument("--once", action="store_true", help="Run one polling cycle and exit.")
    macro_newsflash_run.add_argument(
        "--publish-latest",
        action="store_true",
        help="Publish current observations on the first pass; requires --once.",
    )
    macro_newsflash_run.add_argument("--interval", type=int, help="Override the poll interval in seconds.")

    scheduled_jin10 = subparsers.add_parser("jin10-scheduled", help="Run or inspect scheduled Jin10 events.")
    scheduled_jin10_actions = scheduled_jin10.add_subparsers(dest="jin10_scheduled_action", required=True)
    for action in ("init-db", "status", "run"):
        scheduled_jin10_actions.add_parser(action)

    predict_market = subparsers.add_parser(
        "predict-market",
        help="Discover new Predict.fun markets for manual review.",
    )
    predict_market_subparsers = predict_market.add_subparsers(dest="predict_market_action", required=True)
    predict_market_subparsers.add_parser("init-db", help="Initialize the Predict.fun discovery SQLite database.")
    predict_market_subparsers.add_parser("status", help="Print recently discovered Predict.fun markets.")
    predict_market_run = predict_market_subparsers.add_parser("run", help="Poll Predict.fun for new markets.")
    predict_market_run.add_argument("--once", action="store_true", help="Run one scan and exit.")
    predict_market_run.add_argument("--interval", type=int, help="Override the poll interval in seconds.")

    predict_html = subparsers.add_parser("predict-html", help="Discover Predict.fun topics from webpage feeds.")
    predict_html_subparsers = predict_html.add_subparsers(dest="predict_html_action", required=True)
    predict_html_subparsers.add_parser("status", help="Show HTML discovery state.")
    predict_html_run = predict_html_subparsers.add_parser("run", help="Run the HTML discovery worker.")
    predict_html_run.add_argument("--once", action="store_true")
    predict_html_run.add_argument("--dry-run", action="store_true", help="Do not send newsflashes; requires --once.")

    meme = subparsers.add_parser("meme", help="Run the OdAIly Meme scanner or Telegram watcher.")
    meme_subparsers = meme.add_subparsers(dest="meme_action", required=True)
    meme_scan = meme_subparsers.add_parser("scan", help="Scan OKX BSC and Robinhood migrated tokens and generate Meme drafts.")
    meme_scan.add_argument("--db", default=str(get_paths().processed_dir / "meme_scanner.sqlite3"))
    meme_scan.add_argument("--audit-dir", default=str(get_paths().exports_dir / "meme_scanner"))
    meme_scan.add_argument("--limit", type=int, default=30)
    meme_scan.add_argument(
        "--completed-interval",
        type=int,
        default=int(os.getenv("MEME_COMPLETED_SCAN_INTERVAL") or 300),
    )
    meme_scan.add_argument(
        "--worker-poll-interval",
        type=float,
        default=float(os.getenv("MEME_WORKER_POLL_INTERVAL") or 5),
    )
    meme_scan.add_argument(
        "--token-info-high-interval",
        type=int,
        default=int(os.getenv("MEME_TOKEN_INFO_HIGH_INTERVAL") or 900),
    )
    meme_scan.add_argument(
        "--token-info-low-interval",
        type=int,
        default=int(os.getenv("MEME_TOKEN_INFO_LOW_INTERVAL") or 14400),
    )
    meme_scan.add_argument(
        "--tracking-window",
        type=int,
        default=int(os.getenv("MEME_TRACKING_WINDOW_SECONDS") or 259200),
    )
    meme_scan.add_argument(
        "--token-info-min-gap",
        type=int,
        default=int(os.getenv("MEME_TOKEN_INFO_MIN_GAP_SECONDS") or 3),
    )
    meme_scan.add_argument("--once", action="store_true")
    meme_scan.add_argument("--send", action="store_true")
    meme_scan.add_argument("--push-timeout", type=int, default=20)
    meme_scan.add_argument("--narrative-timeout", type=int, default=90)
    meme_scan.add_argument("--narrative-command")
    meme_scan.add_argument("--force-contract")

    meme_quote_audit = meme_subparsers.add_parser(
        "quote-audit",
        help="Retired command; verification runs only before Meme writing.",
    )
    meme_quote_audit.add_argument("--scanner-db")
    meme_quote_audit.add_argument("--audit-db")
    meme_quote_audit.add_argument("--once", action="store_true", help="Compatibility option for the retired command.")

    meme_fomo_login = meme_subparsers.add_parser(
        "fomo-login",
        help="Open a one-shot, localhost-only FOMO browser login window.",
    )
    meme_fomo_login.add_argument(
        "--timeout",
        type=int,
        default=int(os.getenv("MEME_FOMO_LOGIN_TIMEOUT_SECONDS") or 900),
        help="Maximum seconds to keep the one-shot browser open.",
    )
    meme_fomo_login.add_argument(
        "--cdp-port",
        type=int,
        default=int(os.getenv("MEME_FOMO_LOGIN_CDP_PORT") or 9224),
        help="Loopback-only DevTools port, intended for an SSH tunnel.",
    )

    meme_bloomberg_read = meme_subparsers.add_parser(
        "bloomberg-read",
        help="Read visible paragraphs from one Bloomberg article in the existing Meme browser profile.",
    )
    meme_bloomberg_read.add_argument("article_url", help="An https://www.bloomberg.com/news/... article URL.")
    meme_bloomberg_read.add_argument(
        "--timeout",
        type=int,
        default=int(os.getenv("MEME_FOMO_LOGIN_TIMEOUT_SECONDS") or 900),
        help="Maximum seconds to keep the one-shot browser open.",
    )
    meme_bloomberg_read.add_argument(
        "--output",
        help="Text output path. Defaults to a timestamped file under data/exports/bloomberg/.",
    )
    meme_bloomberg_read.add_argument(
        "--confirm-authorized-use",
        action="store_true",
        help="Confirm the account terms permit programmatic reading and saving for personal research.",
    )

    meme_tg = meme_subparsers.add_parser("tg-watch", help="Listen for repeated CA mentions in Telegram chats.")
    meme_tg.add_argument("--db", default=str(get_paths().processed_dir / "meme_scanner.sqlite3"))
    meme_tg.add_argument("--config", default=str(get_paths().config_dir / "meme_telegram.txt"))
    meme_tg.add_argument(
        "--session",
        default=os.getenv("MEME_TELEGRAM_WATCH_SESSION") or str(get_paths().processed_dir / "meme_telegram_watch"),
    )
    meme_tg.add_argument("--allowed-chats", default=str(get_paths().config_dir / "meme_whitelist.txt"))
    meme_tg.add_argument("--blocked-senders", default=str(get_paths().config_dir / "meme_blocked_senders.txt"))
    meme_tg.add_argument("--window-minutes", type=int, default=20)
    meme_tg.add_argument("--cooldown-hours", type=int, default=6)
    meme_tg.add_argument("--retention-days", type=int, default=90)
    meme_tg.add_argument("--backfill-minutes", type=int, default=20)
    meme_tg.add_argument("--backfill-limit", type=int, default=200)
    meme_tg.add_argument("--check", action="store_true")
    meme_tg.add_argument("--dialogs-limit", type=int, default=300)
    meme_tg.add_argument("--proxy", default="auto")
    meme_tg.add_argument("--timeout", type=int, default=20)
    meme_tg.add_argument("--connection-retries", type=int, default=3)

    meme_discovery = meme_subparsers.add_parser(
        "tg-discover",
        help="Search non-whitelist Telegram groups/channels for 0x-style references.",
    )
    meme_discovery.add_argument("--config", default=str(get_paths().config_dir / "meme_telegram.txt"))
    meme_discovery.add_argument(
        "--session",
        default=os.getenv("MEME_TELEGRAM_DISCOVERY_SESSION")
        or str(get_paths().processed_dir / "meme_telegram_discovery"),
    )
    meme_discovery.add_argument("--allowed-chats", default=str(get_paths().config_dir / "meme_whitelist.txt"))
    meme_discovery.add_argument("--dialogs-limit", type=int, default=300)
    meme_discovery.add_argument("--search", default="0x")
    meme_discovery.add_argument("--limit", type=int, default=2000)
    meme_discovery.add_argument("--samples-per-chat", type=int, default=5)
    meme_discovery.add_argument("--output-dir", default=str(get_paths().exports_dir / "meme_non_whitelist_0x"))
    meme_discovery.add_argument("--proxy", default="auto")
    meme_discovery.add_argument("--timeout", type=int, default=20)
    meme_discovery.add_argument("--connection-retries", type=int, default=3)

    meme_grok_narrative = meme_subparsers.add_parser(
        "grok-narrative",
        help="Submit one token narrative research task to the Grok Bot Routine webhook.",
    )
    meme_grok_narrative.add_argument("--ca", required=True, help="Token contract address or mint.")
    meme_grok_narrative.add_argument("--chain", default="solana", help="Chain name; defaults to solana.")
    meme_grok_narrative.add_argument("--token", help="Optional token name or ticker.")
    meme_grok_narrative.add_argument("--webhook-url", help="Cursor/Grok Bot automation webhook URL.")
    meme_grok_narrative.add_argument(
        "--credentials-file",
        default=str(BACKEND_DIR.parent / "grok.txt"),
        help="Local file containing key=... and header=Authorization: Bearer.",
    )
    meme_grok_narrative.add_argument("--request-id", help="Optional correlation ID; generated when omitted.")
    meme_grok_narrative.add_argument(
        "--callback-url",
        help="Optional public HTTPS callback endpoint for the result JSON.",
    )
    meme_grok_narrative.add_argument(
        "--wait-for-result",
        action="store_true",
        help="Receive the Grok Bot callback on the official server, wait for it, and print the result.",
    )
    meme_grok_narrative.add_argument("--callback-base-url", help="Override the official HTTPS callback endpoint.")
    meme_grok_narrative.add_argument("--result-timeout", type=int, default=900)
    meme_grok_narrative.add_argument("--poll-interval", type=float, default=5)
    meme_grok_narrative.add_argument("--output", help="Optional local path for the returned result JSON.")
    meme_grok_narrative.add_argument("--notes", help="Optional research context or known narrative clues.")
    meme_grok_narrative.add_argument("--timeout", type=int, default=20)

    okx_stock_brief = subparsers.add_parser(
        "okx-stock-brief",
        help="Generate the OKX US stock 30-day market brief from public data.",
    )
    okx_stock_brief.add_argument(
        "--as-of-date",
        type=date.fromisoformat,
        help="Displayed Beijing date; statistics end before this date. Defaults to the latest completed day.",
    )
    okx_stock_brief.add_argument("--json", action="store_true", help="Output auditable JSON instead of the brief.")

    msx_notices = subparsers.add_parser(
        "msx-notices",
        help="Fetch MSX public Chinese notices from the read-only notice API.",
    )
    msx_notices.add_argument("--page-index", type=int, default=1)
    msx_notices.add_argument("--page-size", type=int, default=10)
    msx_notices.add_argument("--sub-type", type=int, help="Filter by MSX notice subtype.")
    msx_notices.add_argument("--list-only", action="store_true", help="Do not fetch article HTML for each notice.")
    msx_notices.add_argument("--json", action="store_true", help="Output machine-readable JSON.")
    msx_notices.add_argument("--api-base-url", help="Override the public MSX API base URL.")

    msx_worker = subparsers.add_parser(
        "msx-notice-worker",
        help="Poll MSX notices and submit new full-text notices to the local pipeline.",
    )
    msx_worker.add_argument("--once", action="store_true", help="Run one polling pass and exit.")
    msx_worker.add_argument("--interval-seconds", type=int, default=600)
    msx_worker.add_argument("--page-size", type=int, default=100)
    msx_worker.add_argument("--api-base-url", help="Override the public MSX API base URL.")

    subparsers.add_parser("doctor", help="Print configuration and schedule diagnostics.")
    return parser.parse_args()


def _dry_run_override(args: argparse.Namespace) -> bool | None:
    if getattr(args, "dry_run", False) and getattr(args, "send", False):
        raise ValueError("--dry-run and --send cannot be used together")
    if getattr(args, "dry_run", False):
        return True
    if getattr(args, "send", False):
        return False
    return None


def run_once_command(args: argparse.Namespace) -> int:
    from packages.tasks.registry import run_task_once

    paths = get_paths()
    result = run_task_once(
        task_id=args.task,
        kind=args.kind,
        config_path=args.config,
        paths=paths,
        dry_run_override=_dry_run_override(args),
        force=args.force,
    )
    print(
        f"[odaily] task={args.task} kind={result.kind} status={result.status} "
        f"run_id={result.run_id} message={result.message}"
    )
    return result.exit_code


def run_worker_command(args: argparse.Namespace) -> int:
    from apscheduler.schedulers.blocking import BlockingScheduler

    from packages.tasks.registry import TASKS, run_task_once

    paths = get_paths()
    ensure_runtime_dirs(paths)
    scheduler = BlockingScheduler(timezone=SHANGHAI_TZ)

    for task_id, task in TASKS.items():
        for schedule in task.schedules:
            scheduler.add_job(
                lambda scheduled_task=task_id, scheduled_kind=schedule.kind: run_task_once(
                    task_id=scheduled_task,
                    kind=scheduled_kind,
                    config_path=None,
                    paths=paths,
                    dry_run_override=None,
                    force=False,
                ),
                schedule.trigger,
                id=schedule.job_id,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
                misfire_grace_time=10,
            )
    descriptions = [
        f"{task_id}:{schedule.description}"
        for task_id, task in TASKS.items()
        for schedule in task.schedules
    ]
    print("[odaily] worker started. " + "; ".join(descriptions))
    scheduler.start()
    return 0


def doctor_command(args: argparse.Namespace) -> int:
    from packages.tasks.registry import TASKS

    paths = get_paths()
    ensure_runtime_dirs(paths)
    print(f"[odaily] root={paths.root_dir}")
    market_settings = load_settings(None)
    gate_settings = load_gate_settings(None)
    print(f"[odaily] us-market config={paths.market_brief_config_path}")
    print(f"[odaily] us-market watchlist={','.join(market_settings.watchlist)}")
    print(f"[odaily] us-market push_endpoint={market_settings.push_endpoint}")
    print(f"[odaily] us-market dry_run={market_settings.dry_run}")
    print(f"[odaily] gate-tradfi config={paths.gate_tradfi_config_path}")
    print(f"[odaily] gate-tradfi tradfi_symbols={','.join(gate_settings.tradfi_symbols)}")
    print(f"[odaily] gate-tradfi push_endpoint={gate_settings.push_endpoint}")
    print(f"[odaily] gate-tradfi dry_run={gate_settings.dry_run}")
    for task_id, task in TASKS.items():
        schedules = ", ".join(schedule.description for schedule in task.schedules)
        print(f"[odaily] schedules {task_id}: {schedules}")
    return 0


def x_init_db_command(args: argparse.Namespace) -> int:
    from packages.x_capture.repository import create_x_capture_repository

    repository = create_x_capture_repository(None)
    repository.init_schema()
    print("[odaily] x-capture database schema initialized")
    return 0


def console_grant_admin_command(args: argparse.Namespace) -> int:
    from packages.common.console_auth import create_console_auth_repository

    repository = create_console_auth_repository(None)
    repository.init_schema()
    record = repository.upsert_admin(args.email)
    print(f"[odaily] console admin granted email={record.email}")
    return 0


def console_revoke_admin_command(args: argparse.Namespace) -> int:
    from packages.common.console_auth import create_console_auth_repository

    repository = create_console_auth_repository(None)
    repository.init_schema()
    removed = repository.delete_admin(args.email)
    print(f"[odaily] console admin revoked email={args.email.strip().lower()} removed={removed}")
    return 0 if removed else 1


def console_list_admins_command(args: argparse.Namespace) -> int:
    from packages.common.console_auth import create_console_auth_repository

    repository = create_console_auth_repository(None)
    repository.init_schema()
    admins = repository.list_admins()
    for admin in admins:
        print(f"{admin.email}\tcreated_at={admin.created_at}\tupdated_at={admin.updated_at}")
    print(f"[odaily] console admin count={len(admins)}")
    return 0


def editor_plugin_init_command(args: argparse.Namespace) -> int:
    from packages.common.editor_plugin_auth import create_editor_plugin_auth_repository
    from packages.pipeline_timing import create_pipeline_timing_repository
    from packages.x_capture.repository import create_x_capture_repository

    repository = create_editor_plugin_auth_repository(None)
    repository.init_schema()
    create_x_capture_repository(None).init_schema()
    create_pipeline_timing_repository(None).init_schema()
    print("[odaily] editor plugin database schema initialized")
    return 0


def editor_plugin_grant_user_command(args: argparse.Namespace) -> int:
    from packages.common.editor_plugin_auth import create_editor_plugin_auth_repository

    repository = create_editor_plugin_auth_repository(None)
    repository.init_schema()
    record = repository.upsert_user(args.email, args.display_name, enabled=True)
    print(
        "[odaily] editor plugin user granted "
        f"email={record.email} display_name={record.display_name or '-'} enabled={record.enabled}"
    )
    return 0


def editor_plugin_revoke_user_command(args: argparse.Namespace) -> int:
    from packages.common.editor_plugin_auth import create_editor_plugin_auth_repository

    repository = create_editor_plugin_auth_repository(None)
    repository.init_schema()
    removed = repository.delete_user(args.email)
    print(f"[odaily] editor plugin user revoked email={args.email.strip().lower()} removed={removed}")
    return 0 if removed else 1


def editor_plugin_list_users_command(args: argparse.Namespace) -> int:
    from packages.common.editor_plugin_auth import create_editor_plugin_auth_repository

    repository = create_editor_plugin_auth_repository(None)
    repository.init_schema()
    users = repository.list_users()
    for user in users:
        print(
            f"{user.email}\tdisplay_name={user.display_name or '-'}\tenabled={user.enabled}"
            f"\tcreated_at={user.created_at}\tupdated_at={user.updated_at}"
        )
    print(f"[odaily] editor plugin user count={len(users)}")
    return 0


def editor_plugin_api_server_command(args: argparse.Namespace) -> int:
    from packages.editor_plugin_api import run_editor_plugin_api_server

    return run_editor_plugin_api_server(
        database_url=None,
        host=args.host,
        port=args.port,
    )


def hottopic_worker_command(args: argparse.Namespace) -> int:
    from packages.hottopic import run_worker

    seed_path = BACKEND_DIR / "packages" / "hottopic" / "initial_accounts.csv" if args.seed else None
    return run_worker(
        database_path=Path(args.database).expanduser().resolve() if args.database else None,
        seed_path=seed_path,
        once=args.once,
        model=args.model,
        workers=args.workers,
    )


def x_agent_investment_leads_worker_command(args: argparse.Namespace) -> int:
    from packages.investment_leads.service import run_worker

    paths = get_paths()
    ensure_runtime_dirs(paths)
    database_path = Path(args.database).expanduser().resolve() if args.database else paths.runtime_dir / "hottopic.sqlite"
    return run_worker(database_path, once=args.once)


def x_agent_import_screening_command(args: argparse.Namespace) -> int:
    from packages.hottopic import HotTopicService

    service = HotTopicService(Path(args.database).expanduser().resolve() if args.database else None)
    try:
        result = service.import_x_agent_screening_report(
            Path(args.report).expanduser().resolve(),
            apply_suggestions=bool(args.apply_suggestions),
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    finally:
        service.close()


def x_agent_retry_failed_command(args: argparse.Namespace) -> int:
    from packages.hottopic import HotTopicService

    service = HotTopicService(Path(args.database).expanduser().resolve() if args.database else None)
    try:
        print(json.dumps({"requeued": service.retry_failed_x_agent_jobs(module=args.module or "", limit=args.limit)}, ensure_ascii=False))
        return 0
    finally:
        service.close()


def x_agent_backfill_command(args: argparse.Namespace) -> int:
    from packages.hottopic import HotTopicService

    service = HotTopicService(Path(args.database).expanduser().resolve() if args.database else None)
    try:
        result = service.backfill_x_agent_inbox(
            module=args.module,
            since=args.since,
            limit=args.limit,
            apply=bool(args.apply),
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    finally:
        service.close()


def x_agent_account_audit_command(args: argparse.Namespace) -> int:
    from dotenv import load_dotenv
    from packages.hottopic import HotTopicService

    load_dotenv()
    service = HotTopicService(Path(args.database).expanduser().resolve() if args.database else None)
    try:
        result = service.run_account_audit(
            trigger_kind="cli",
            force=bool(args.force),
            limit=args.limit,
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("status") in {"succeeded", "skipped"} else 1
    finally:
        service.close()


def editor_plugin_local_feed_status_command(args: argparse.Namespace) -> int:
    from dotenv import load_dotenv

    from packages.editor_plugin_local_store import LocalEditorPluginStore

    load_dotenv()
    paths = get_paths()
    ensure_runtime_dirs(paths)
    local_feed_max_age_hours = int(os.getenv("EDITOR_PLUGIN_LOCAL_FEED_MAX_AGE_HOURS") or 2)
    max_age_hours = args.max_age_hours or local_feed_max_age_hours
    store = LocalEditorPluginStore(paths.runtime_dir / "editor_plugin_local.sqlite")
    payload = store.stats(max_age_hours=max_age_hours)
    payload["settings"] = {
        "local_feed_sync_interval_seconds": float(os.getenv("EDITOR_PLUGIN_LOCAL_FEED_SYNC_INTERVAL_SECONDS") or 30.0),
        "local_feed_max_age_hours": local_feed_max_age_hours,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


def local_pipeline_server_command(args: argparse.Namespace) -> int:
    from packages.local_pipeline import run_local_pipeline_server

    run_local_pipeline_server(
        database_url=None,
        host=args.host,
        port=args.port,
    )
    return 0


def local_classifier_server_command(args: argparse.Namespace) -> int:
    from packages.local_classifier.server import run_server

    return run_server(
        host=args.host,
        port=args.port,
        model_dir=args.model_dir,
        intra_op_threads=args.threads,
    )


def equity_jury_server_command(args: argparse.Namespace) -> int:
    from packages.equity_jury.server import run_server

    return run_server(
        host=args.host,
        port=args.port,
        model_dir=args.model_dir,
        intra_op_threads=args.threads,
    )


def ai_text_self_upgrade_replay_command(args: argparse.Namespace) -> int:
    from packages.ai_text_self_upgrade import (
        AITextSelfUpgradeRepository,
        AITextSelfUpgradeService,
        PostgresAITextSelfUpgradeRepository,
        build_ai_text_self_upgrade_clients,
    )
    from packages.common.storage import load_storage_settings
    from packages.editor_plugin_api import load_editor_plugin_api_settings
    from packages.system_observability.runtime import system_observability_directory

    since = datetime.fromisoformat(args.since)
    until = datetime.fromisoformat(args.until)
    if since.tzinfo is None or until.tzinfo is None or since >= until:
        raise ValueError("--since 和 --until 必须是有效且带时区的 ISO 8601 时间，且 since 早于 until")

    x_settings = load_x_processing_settings()
    api_settings = load_editor_plugin_api_settings()
    client, fallback_client, fallback_model, fallback_effort = build_ai_text_self_upgrade_clients(
        x_settings,
        timeout_seconds=api_settings.generation_timeout_seconds,
    )
    storage = load_storage_settings()
    paths = get_paths()
    observability_dir = system_observability_directory(paths.runtime_dir)
    repository = (
        PostgresAITextSelfUpgradeRepository(recover_inflight=False)
        if storage.backend == "postgres"
        else AITextSelfUpgradeRepository(
            observability_dir / "ai_text_self_upgrade.sqlite",
            recover_inflight=False,
        )
    )
    service = AITextSelfUpgradeService(
        storage.sqlite_path,
        repository,
        client,
        fallback_client=fallback_client,
        fallback_model=fallback_model,
        fallback_reasoning_effort=fallback_effort,
    )
    run_key = f"replay:{since.isoformat()}:{until.isoformat()}:{datetime.now(UTC).isoformat()}"
    if not repository.start_run(run_key):
        raise RuntimeError("这个时间窗口的回放批次已经执行过")
    result = service.run_batch(run_key=run_key, since=since.isoformat(), until=until.isoformat())
    print(json.dumps({"run_key": run_key, **result}, ensure_ascii=False, indent=2))
    return 1 if result["cases_failed"] else 0


def local_pipeline_skip_legacy_command(args: argparse.Namespace) -> int:
    from packages.x_processing.repository import create_x_processing_repository

    repository = create_x_processing_repository(None)
    if not args.execute:
        count = repository.count_legacy_unfinished_tasks()
        print(
            "[odaily] local pipeline legacy skip dry-run "
            f"count={count}. Re-run with --execute to update tasks."
        )
        return 0
    count = repository.mark_legacy_unfinished_tasks_skipped()
    print(f"[odaily] local pipeline legacy tasks skipped count={count}")
    return 0


def local_pipeline_exhaust_command(args: argparse.Namespace) -> int:
    from packages.local_pipeline.postgres_queue import create_local_pipeline_queue

    paths = get_paths()
    settings = load_local_pipeline_settings()
    queue = create_local_pipeline_queue(paths.runtime_dir / "local_pipeline.sqlite", max_attempts=settings.max_attempts)
    candidates = queue.list_over_limit_jobs()
    if not args.execute:
        print(
            json.dumps(
                {
                    "storage_epoch": queue.storage_epoch,
                    "max_attempts": queue.max_attempts,
                    "count": len(candidates),
                    "jobs": candidates,
                    "execute_hint": "Re-run with --execute to mark these queue rows exhausted.",
                },
                ensure_ascii=False,
                indent=2,
                default=str,
            )
        )
        return 0
    count = queue.exhaust_over_limit_jobs()
    print(
        f"[odaily] local pipeline over-limit jobs exhausted count={count} "
        f"max_attempts={queue.max_attempts} storage_epoch={queue.storage_epoch}"
    )
    return 0


def x_capture_worker_command(args: argparse.Namespace) -> int:
    import signal

    from packages.common.fxtwitter_fallback import default_x_user_id_cache_path
    from packages.common.source_exclusions import SourceExclusionMatcher, create_source_exclusion_repository
    from packages.local_pipeline import LocalPipelineClient
    from packages.x_capture import FXTwitterClient, XCaptureWorker, XListCircuitBreaker, XListSSRClient
    from packages.x_capture.repository import create_x_capture_repository

    settings = load_x_capture_worker_settings()
    repository = create_x_capture_repository(None)
    list_client: XListSSRClient | None = None
    if (
        settings.list_enabled
        and settings.list_id
        and settings.list_auth_token
        and settings.list_ct0
    ):
        list_client = XListSSRClient(
            list_id=settings.list_id,
            auth_token=settings.list_auth_token,
            ct0=settings.list_ct0,
            auth_env_file=settings.list_auth_env_file,
            timeout_seconds=settings.list_timeout_seconds,
            circuit=XListCircuitBreaker(
                transient_cooldown_seconds=settings.list_transient_cooldown_seconds,
                auth_cooldown_seconds=settings.list_auth_cooldown_seconds,
            ),
        )
    client = FXTwitterClient(
        timeline_timeout_seconds=settings.timeline_timeout_seconds,
        timeline_retries=settings.timeline_retries,
        timeline_retry_delay_seconds=settings.timeline_retry_delay_seconds,
        user_id_cache_path=default_x_user_id_cache_path("x_capture"),
        timeline_mode=settings.timeline_mode,
        primary_circuit_failure_threshold=settings.primary_circuit_failure_threshold,
        primary_circuit_cooldown_seconds=settings.primary_circuit_cooldown_seconds,
        detail_fallback=list_client.fetch_detail if list_client is not None else None,
    )
    worker = XCaptureWorker(
        repository=repository,
        client=client,
        config_reload_interval_seconds=settings.config_reload_interval_seconds,
        attempt_retention_days=settings.attempt_retention_days,
        freshness_window_seconds=settings.processing_freshness_window_seconds,
        pipeline_client=LocalPipelineClient(),
        exclusion_matcher=SourceExclusionMatcher(create_source_exclusion_repository(None)),
        min_request_interval_seconds=settings.min_request_interval_seconds,
        detail_workers=settings.detail_workers,
        list_client=list_client,
        list_poll_interval_seconds=settings.list_poll_interval_seconds,
        list_poll_jitter_seconds=settings.list_poll_jitter_seconds,
        list_members_file=settings.list_members_file,
    )
    if args.once:
        try:
            stats = worker.run_once()
            print(f"[odaily] x-capture once completed. accounts={len(stats)}")
            return 0 if all(item.status == "success" for item in stats) else 1
        finally:
            client.close()
            if list_client is not None:
                list_client.close()

    def handle_stop(_signum, _frame) -> None:
        worker.stop()

    previous_sigterm = signal.getsignal(signal.SIGTERM)
    previous_sigint = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGINT, handle_stop)
    try:
        worker.run_forever()
    finally:
        signal.signal(signal.SIGTERM, previous_sigterm)
        signal.signal(signal.SIGINT, previous_sigint)
    return 0


def binance_square_init_db_command(args: argparse.Namespace) -> int:
    from packages.binance_square import create_binance_square_repository

    create_binance_square_repository().init_schema()
    print("[odaily] binance square database schema initialized; monitoring remains disabled")
    return 0


def binance_square_worker_command(args: argparse.Namespace) -> int:
    from packages.binance_square import BinanceSquareWorker, create_binance_square_repository
    from packages.common.source_exclusions import SourceExclusionMatcher, create_source_exclusion_repository
    from packages.local_pipeline import LocalPipelineClient

    repository = create_binance_square_repository()
    worker = BinanceSquareWorker(
        repository=repository,
        pipeline_client=LocalPipelineClient(),
        exclusion_matcher=SourceExclusionMatcher(create_source_exclusion_repository(None)),
    )
    if args.once:
        stats = worker.run_once()
        worker.client.close()
        print(f"[odaily] binance square once completed. accounts={len(stats)}")
        return 0 if all(item.status == "success" for item in stats) else 1
    worker.run_forever()
    return 0


def non_mainstream_media_init_db_command(args: argparse.Namespace) -> int:
    from packages.non_mainstream_media import create_non_mainstream_media_repository, get_site_registry

    repository = create_non_mainstream_media_repository(None)
    repository.init_schema()
    repository.init_schema()
    repository.sync_sources(list(get_site_registry().values()))
    print("[odaily] non-mainstream media database schema initialized")
    return 0


def non_mainstream_media_worker_command(args: argparse.Namespace) -> int:
    from packages.common.source_exclusions import SourceExclusionMatcher, create_source_exclusion_repository
    from packages.local_pipeline import LocalPipelineClient
    from packages.non_mainstream_media import NonMainstreamMediaWorker, create_non_mainstream_media_repository

    repository = create_non_mainstream_media_repository(None)
    repository.init_schema()
    worker = NonMainstreamMediaWorker(
        repository=repository,
        pipeline_client=LocalPipelineClient(),
        exclusion_matcher=SourceExclusionMatcher(create_source_exclusion_repository(None)),
    )
    if args.once:
        stats = worker.run_once()
        print(f"[odaily] non-mainstream media once completed. sources={len(stats)}")
        return 0 if all(item.status == "success" for item in stats) else 1
    worker.run_forever()
    return 0


def telegram_discovery_worker_command(args: argparse.Namespace) -> int:
    from packages.common.source_exclusions import SourceExclusionMatcher, create_source_exclusion_repository
    from packages.local_pipeline import LocalPipelineClient
    from packages.non_mainstream_media import TelegramDiscoveryWorker, create_non_mainstream_media_repository

    repository = create_non_mainstream_media_repository(None)
    repository.init_schema()
    worker = TelegramDiscoveryWorker(
        repository=repository,
        settings=load_telegram_discovery_settings(),
        pipeline_client=LocalPipelineClient(),
        exclusion_matcher=SourceExclusionMatcher(create_source_exclusion_repository(None)),
    )
    asyncio.run(worker.run_forever())
    return 0


def external_media_alert_init_db_command(args: argparse.Namespace) -> int:
    from packages.external_media_alert import create_external_media_alert_repository
    from packages.x_processing.repository import create_x_processing_repository

    paths = get_paths()
    x_repository = create_x_processing_repository(None)
    x_repository.init_schema()
    x_repository.seed_prompt_templates(root_dir=paths.root_dir)
    repository = create_external_media_alert_repository(None)
    repository.init_schema()
    print("[odaily] external media alert database schema initialized")
    return 0


def external_media_alert_worker_command(args: argparse.Namespace) -> int:
    from packages.external_media_alert import ExternalMediaAlertWorker, create_external_media_alert_repository

    ensure_runtime_dirs(get_paths())
    repository = create_external_media_alert_repository(None)
    worker = ExternalMediaAlertWorker(
        stage=args.stage,
        repository=repository,
        settings=load_external_media_alert_settings(),
    )
    if args.once:
        result = worker.run_once()
        print(
            f"[odaily] external media alert once stage={result.stage} "
            f"processed={result.processed} failed={result.failed} message={result.message}"
        )
        return result.exit_code
    worker.run_forever()
    return 0


def external_media_alert_fetcher_command(args: argparse.Namespace) -> int:
    from packages.external_media_alert import ExternalMediaFetcher, create_external_media_alert_repository

    settings = load_external_media_alert_settings()
    repository = create_external_media_alert_repository(None)
    fetcher = ExternalMediaFetcher(
        repository=repository,
        request_timeout_seconds=settings.request_timeout_seconds,
        max_attempts=settings.retry.max_attempts,
        backoff_seconds=settings.retry.backoff_seconds,
    )
    if args.once:
        stats = fetcher.run_once()
        print(
            "[odaily] external media fetcher once completed. "
            f"sources={len(stats)} saved={sum(item.saved_count for item in stats)} "
            f"duplicates={sum(item.duplicate_count for item in stats)}"
        )
        return 0 if all(item.status == "success" for item in stats) else 1
    fetcher.run_forever()
    return 0


def jin10_init_db_command(args: argparse.Namespace) -> int:
    from packages.jin10_monitor.repository import create_jin10_monitor_repository
    from packages.x_capture.repository import create_x_capture_repository
    from packages.x_processing.repository import create_x_processing_repository

    paths = get_paths()
    create_x_capture_repository(None).init_schema()
    x_repository = create_x_processing_repository(None)
    x_repository.init_schema()
    x_repository.seed_prompt_templates(root_dir=paths.root_dir)
    create_jin10_monitor_repository(None).init_schema()
    print("[odaily] Jin10 monitor database schema initialized")
    return 0


def jin10_monitor_worker_command(args: argparse.Namespace) -> int:
    from packages.common.source_exclusions import SourceExclusionMatcher, create_source_exclusion_repository
    from packages.jin10_monitor import Jin10MonitorWorker
    from packages.jin10_monitor.repository import create_jin10_monitor_repository
    from packages.local_pipeline import LocalPipelineClient

    repository = create_jin10_monitor_repository(None)
    worker = Jin10MonitorWorker(
        repository=repository,
        pipeline_client=LocalPipelineClient(),
        exclusion_matcher=SourceExclusionMatcher(create_source_exclusion_repository(None)),
    )
    if args.once:
        result = worker.run_once()
        print(
            "[odaily] jin10 monitor once "
            f"status={result.status} fetched={result.fetched} seeded={result.seeded} "
            f"new={result.new} saved={result.saved} error={result.error or '-'}"
        )
        return 0 if result.status in {"success", "disabled"} else 1
    worker.run_forever()
    return 0


def x_process_init_db_command(args: argparse.Namespace) -> int:
    from packages.x_capture.repository import create_x_capture_repository
    from packages.x_processing.repository import create_x_processing_repository

    paths = get_paths()
    create_x_capture_repository(None).init_schema()
    repository = create_x_processing_repository(None)
    repository.init_schema()
    repository.seed_prompt_templates(root_dir=paths.root_dir)
    deleted = 0 if args.skip_clear_pending else repository.clear_old_pending_x_tasks()
    print(f"[odaily] x-processing database schema initialized. deleted_pending={deleted}")
    return 0


def x_process_publish_prompt_version_command(args: argparse.Namespace) -> int:
    from packages.x_processing.prompt_rules import X_ARTICLE_WRITER_RULES
    from packages.x_processing.repository import create_x_processing_repository

    repository = create_x_processing_repository(None)
    version, changed = repository.append_prompt_version(
        template_key=args.template_key,
        appendix=X_ARTICLE_WRITER_RULES,
        note="append X Article compact editing rules",
    )
    print(
        "[odaily] prompt migration completed "
        f"template_key={version.template_key} version_id={version.id} "
        f"version_number={version.version_number} changed={str(changed).lower()}"
    )
    return 0


def x_process_publish_chain_title_policy_command(args: argparse.Namespace) -> int:
    from packages.x_processing.repository import (
        CHAIN_ONCHAIN_TITLE_POLICY,
        CHAIN_POSITION_FEATURE_MODE_RULES,
        create_x_processing_repository,
    )

    repository = create_x_processing_repository(None)
    version, prompt_changed, feature_mode_changed = repository.publish_prompt_policy(
        template_key="x_onchain_writer",
        prompt_appendix=CHAIN_ONCHAIN_TITLE_POLICY,
        feature_mode_appendix=CHAIN_POSITION_FEATURE_MODE_RULES,
        note="retain chain operator in every title and gate position feature headlines at $10M",
    )
    print(
        "[odaily] chain title policy published "
        f"template_key={version.template_key} version_id={version.id} "
        f"version_number={version.version_number} "
        f"prompt_changed={str(prompt_changed).lower()} "
        f"feature_mode_changed={str(feature_mode_changed).lower()}"
    )
    return 0


def publisher_init_config_command(args: argparse.Namespace) -> int:
    saved = save_publisher_rule_config(load_publisher_rule_config(), updated_by="system")
    print(f"[odaily] publisher config initialized updated_at={saved.updated_at}")
    return 0


def x_process_worker_command(args: argparse.Namespace) -> int:
    from packages.x_capture.repository import create_x_capture_repository
    from packages.x_processing import XProcessingWorker
    from packages.x_processing.repository import create_x_processing_repository

    legacy_enabled = (os.getenv("ENABLE_LEGACY_X_PROCESS_WORKERS") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if not legacy_enabled:
        print(
            "[odaily] legacy x-processing worker disabled; "
            "set ENABLE_LEGACY_X_PROCESS_WORKERS=true only for an intentional rollback"
        )
        return 0

    ensure_runtime_dirs(get_paths())
    x_capture_repository = create_x_capture_repository(None)
    repository = create_x_processing_repository(None)
    worker = XProcessingWorker(
        stage=args.stage,
        repository=repository,
        settings=load_x_processing_settings(),
        x_capture_repository=x_capture_repository,
    )
    if args.once:
        result = worker.run_once()
        print(
            f"[odaily] x-processing once stage={result.stage} "
            f"processed={result.processed} failed={result.failed} message={result.message}"
        )
        return result.exit_code
    worker.run_forever()
    return 0


def competitor_init_db_command(args: argparse.Namespace) -> int:
    from packages.competitor_monitor import create_competitor_monitor_repository

    repository = create_competitor_monitor_repository(None)
    repository.init_schema()
    print("[odaily] competitor/searcher database schema initialized")
    return 0


def newsflash_ops_init_db_command(args: argparse.Namespace) -> int:
    from packages.newsflash_operations import create_newsflash_operations_repository
    from packages.x_processing.repository import create_x_processing_repository

    create_x_processing_repository(None).init_schema()
    create_newsflash_operations_repository()
    print("[odaily] newsflash operations database schema initialized")
    return 0


def newsflash_ops_import_xlsx_command(args: argparse.Namespace) -> int:
    from datetime import date

    from packages.newsflash_operations import create_newsflash_operations_repository
    from packages.x_processing.repository import create_x_processing_repository

    create_x_processing_repository(None).init_schema()
    repository = create_newsflash_operations_repository()
    result = repository.import_xlsx(
        Path(args.path).expanduser().resolve(),
        start_date=date.fromisoformat(args.start_date),
        end_date=date.fromisoformat(args.end_date),
        preserve_existing=args.preserve_existing,
    )
    print(
        "[odaily] newsflash operations XLSX imported "
        f"read={result['read']} matched={result['matched']} skipped={result['skipped']} "
        f"skipped_existing={result['skipped_existing']} "
        f"reconciled_odaily={result['reconciled_odaily']}"
    )
    return 0


def newsflash_ops_seed_confirmed_week_command(args: argparse.Namespace) -> int:
    from packages.newsflash_operations import create_newsflash_operations_repository
    from packages.x_processing.repository import create_x_processing_repository

    create_x_processing_repository(None).init_schema()
    repository = create_newsflash_operations_repository()
    repository.seed_confirmed_week()
    print("[odaily] confirmed duty schedule seeded week_start=2026-07-20 report_month=2026-07")
    return 0


def competitor_prune_excluded_events_command(args: argparse.Namespace) -> int:
    from packages.competitor_monitor import create_competitor_monitor_repository

    repository = create_competitor_monitor_repository(None)
    result = repository.prune_excluded_event_sources()
    print(
        "[odaily] competitor excluded events pruned "
        f"matched_items={result['matched_items']} "
        f"removed_sources={result['removed_sources']} "
        f"deleted_events={result['deleted_events']} "
        f"updated_events={result['updated_events']}"
    )
    return 0


def competitor_prune_orphan_events_command(args: argparse.Namespace) -> int:
    from packages.competitor_monitor import create_competitor_monitor_repository

    repository = create_competitor_monitor_repository(None)
    deleted = repository.prune_orphan_events()
    print(f"[odaily] competitor orphan events pruned deleted_events={deleted}")
    return 0


def competitor_repair_newsflash_time_command(args: argparse.Namespace) -> int:
    from packages.competitor_monitor import create_competitor_monitor_repository

    since = _repair_date_boundary(args.since) if args.since else None
    until = _repair_date_boundary(args.until) if args.until else None
    if since and until and since >= until:
        raise SystemExit("--since must be earlier than --until")
    repository = create_competitor_monitor_repository(None)
    result = repository.repair_newsflash_timestamps(since=since, until=until, source=args.source)
    print(
        "[odaily] competitor newsflash timestamps repaired "
        f"updated_items={result['updated_items']} "
        f"updated_events={result['updated_events']}"
    )
    return 0


def _repair_date_boundary(value: str) -> datetime:
    day = date.fromisoformat(value)
    return datetime(day.year, day.month, day.day, tzinfo=SHANGHAI_TZ)


def competitor_monitor_worker_command(args: argparse.Namespace) -> int:
    from packages.common.source_exclusions import SourceExclusionMatcher, create_source_exclusion_repository
    from packages.local_pipeline import LocalPipelineClient
    from packages.competitor_monitor import (
        CompetitorMonitorWorker,
        create_competitor_monitor_repository,
    )

    repository = create_competitor_monitor_repository(None)
    worker = CompetitorMonitorWorker(
        repository=repository,
        settings=load_competitor_monitor_settings(),
        pipeline_client=LocalPipelineClient(),
        exclusion_matcher=SourceExclusionMatcher(create_source_exclusion_repository(None)),
    )
    if args.once:
        result = worker.run_once()
        print(
            "[odaily] competitor monitor once "
            f"fetched={result.fetched} tasks={result.task_inserted} references={result.reference_inserted} "
            f"events={result.events_updated} "
            f"expired_for_tasks={result.expired_for_tasks} "
            f"event_elapsed_seconds={result.event_elapsed_seconds:.1f} "
            f"fetched_by_source={result.fetched_by_source} "
            f"expired_for_tasks_by_source={result.expired_for_tasks_by_source} "
            f"failed={result.failed_sources}"
        )
        return 0 if not result.failed_sources else 1
    worker.run_forever()
    return 0


def whale_watch_init_db_command(args: argparse.Namespace) -> int:
    from packages.whale_watch import create_whale_watch_repository

    create_whale_watch_repository(None).init_schema()
    print("[odaily] whale watch database schema initialized")
    return 0


def whale_watch_worker_command(args: argparse.Namespace) -> int:
    from packages.whale_watch import WhaleWatchWorker, create_whale_watch_repository

    repository = create_whale_watch_repository(None)
    worker = WhaleWatchWorker(repository=repository, settings=load_whale_watch_settings())
    if args.once:
        result = worker.run_once()
        print(
            "[odaily] whale watch once "
            f"addresses={result.addresses} chains={result.chains} pairs={result.processed_pairs} "
            f"seeded={result.seeded_pairs} detected={result.detected} inserted={result.inserted} "
            f"sent={result.sent} failed={len(result.failed)}"
        )
        return 0 if not result.failed else 1
    worker.run_forever()
    return 0


def whale_watch_list_addresses_command(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime, timedelta

    from packages.whale_watch import create_whale_watch_repository

    repository = create_whale_watch_repository(None)
    if args.created_since_hours is not None:
        since = datetime.now(UTC) - timedelta(hours=args.created_since_hours)
        addresses = repository.list_addresses_created_since(since=since)
    else:
        addresses = repository.list_addresses(include_disabled=args.include_disabled)
    for address in addresses:
        print(
            f"id={address.id}\taddress={address.address}\tlabel={address.label}\tenabled={address.enabled}"
            f"\tcreated_by={address.created_by or '-'}\tupdated_by={address.updated_by or '-'}"
            f"\tcreated_at={address.created_at}\tupdated_at={address.updated_at}"
        )
    print(f"[odaily] whale watch address count={len(addresses)}")
    return 0


def whale_watch_delete_addresses_command(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime, timedelta

    from packages.whale_watch import create_whale_watch_repository

    repository = create_whale_watch_repository(None)
    selected_ids: list[int] = []
    if args.ids:
        selected_ids.extend(args.ids)
    if args.created_since_hours is not None:
        since = datetime.now(UTC) - timedelta(hours=args.created_since_hours)
        selected_ids.extend(address.id for address in repository.list_addresses_created_since(since=since))

    unique_ids = sorted(set(selected_ids))
    if not unique_ids:
        print("[odaily] whale watch delete skipped: no matched address ids")
        return 1

    if not args.execute:
        print(
            "[odaily] whale watch delete dry-run "
            f"matched_ids={','.join(str(item) for item in unique_ids)} count={len(unique_ids)}"
        )
        return 0

    deleted = repository.delete_addresses(ids=unique_ids)
    print(f"[odaily] whale watch delete completed deleted={deleted} requested={len(unique_ids)}")
    return 0 if deleted == len(unique_ids) else 1


def pipeline_supervisor_command(args: argparse.Namespace) -> int:
    from packages.pipeline_supervisor import PipelineSupervisorWorker, create_pipeline_supervisor_repository

    repository = create_pipeline_supervisor_repository(None)
    worker = PipelineSupervisorWorker(repository=repository, settings=load_pipeline_supervisor_settings())
    if args.once:
        result = worker.run_once()
        print(
            "[odaily] pipeline supervisor once "
            f"checked={result.checked} sent={result.sent} suppressed={result.suppressed}"
        )
        return 0
    worker.run_forever()
    return 0


def telegram_test_command(args: argparse.Namespace) -> int:
    from packages.x_processing.telegram import TelegramClient

    settings = load_x_processing_settings()
    client = TelegramClient(
        bot_token=settings.telegram_bot_token,
        chat_id=settings.telegram_chat_id,
        message_thread_id=settings.telegram_message_thread_id,
        timeout_seconds=settings.telegram_timeout_seconds,
        max_attempts=settings.retry.max_attempts,
        backoff_seconds=settings.retry.backoff_seconds,
    )
    result = client.send_message(args.text, message_thread_id=args.message_thread_id)
    if result.ok:
        print(
            "[odaily] telegram test sent "
            f"status_code={result.status_code} message_thread_id={args.message_thread_id or settings.telegram_message_thread_id}"
        )
        return 0
    if result.skipped:
        print(f"[odaily] telegram test skipped: {result.error}", file=sys.stderr)
        return 1
    print(f"[odaily] telegram test failed: {result.error}", file=sys.stderr)
    if result.response_text:
        print(result.response_text[:1000], file=sys.stderr)
    return 1


def telegram_create_topic_command(args: argparse.Namespace) -> int:
    from packages.x_processing.telegram import TelegramClient

    settings = load_x_processing_settings()
    client = TelegramClient(
        bot_token=settings.telegram_bot_token,
        chat_id=settings.telegram_chat_id,
        message_thread_id=settings.telegram_message_thread_id,
        timeout_seconds=settings.telegram_timeout_seconds,
        max_attempts=settings.retry.max_attempts,
        backoff_seconds=settings.retry.backoff_seconds,
    )
    result = client.create_forum_topic(args.name)
    if result.ok:
        message_thread_id = None
        if isinstance(result.response_json, dict):
            topic = result.response_json.get("result")
            if isinstance(topic, dict):
                message_thread_id = topic.get("message_thread_id")
        print(f"[odaily] telegram topic created name={args.name} message_thread_id={message_thread_id}")
        return 0 if message_thread_id is not None else 1
    if result.skipped:
        print(f"[odaily] telegram topic create skipped: {result.error}", file=sys.stderr)
        return 1
    print(f"[odaily] telegram topic create failed: {result.error}", file=sys.stderr)
    if result.response_text:
        print(result.response_text[:1000], file=sys.stderr)
    return 1


def writer3_init_db_command(args: argparse.Namespace) -> int:
    from packages.writer3 import create_writer3_repository

    repository = create_writer3_repository(None)
    repository.init_schema()
    print("[odaily] writer3 database schema initialized")
    return 0


def writer3_backfill_odaily_command(args: argparse.Namespace) -> int:
    from packages.writer3 import backfill_odaily_references, create_writer3_repository

    settings = load_writer3_settings()
    repository = create_writer3_repository(None)
    repository.init_schema()
    result = backfill_odaily_references(
        repository=repository,
        days=args.days,
        timeout_seconds=settings.request_timeout_seconds,
    )
    print(
        "[odaily] writer3 odaily backfill "
        f"days={args.days} pages={result['pages']} fetched={result['fetched']} upserted={result['upserted']}"
    )
    return 0


def writer3_sync_index_command(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime, timedelta

    from packages.writer3 import Writer3Index, create_writer3_repository

    paths = get_paths()
    ensure_runtime_dirs(paths)
    repository = create_writer3_repository(None)
    index = Writer3Index(paths.writer3_index_path)
    since = datetime.now(UTC) - timedelta(days=args.days)
    references = repository.list_odaily_references(since=since)
    upserted = index.upsert_references(references)
    pruned = index.prune_before(since)
    print(f"[odaily] writer3 index synced days={args.days} upserted={upserted} pruned={pruned}")
    return 0


def writer3_worker_command(args: argparse.Namespace) -> int:
    from packages.writer3 import Writer3Index, Writer3Worker, create_writer3_repository

    paths = get_paths()
    ensure_runtime_dirs(paths)
    repository = create_writer3_repository(None)
    index = Writer3Index(paths.writer3_index_path)
    settings = load_writer3_settings()
    worker = Writer3Worker(repository=repository, index=index, settings=settings)
    if args.once:
        result = worker.run_once()
        print(
            "[odaily] writer3 once "
            f"processed={result.processed} sent={result.sent} skipped={result.skipped} "
            f"failed={result.failed} message={result.message}"
        )
        return result.exit_code
    worker.run_forever()
    return 0


def writer3_reset_task_command(args: argparse.Namespace) -> int:
    from packages.writer3 import create_writer3_repository

    repository = create_writer3_repository(None)
    changed = repository.reset_task(args.task_id)
    print(f"[odaily] writer3 reset task_id={args.task_id} changed={changed}")
    return 0 if changed else 1


def fact_auditor_command(args: argparse.Namespace) -> int:
    from packages.fact_auditor.settings import load_settings as load_fact_settings
    if args.command == "fact-auditor-retry":
        from packages.common.storage import load_storage_settings
        from packages.fact_auditor.repository import create_fact_review_repository
        result = create_fact_review_repository(load_storage_settings().sqlite_path).retry(args.check_id)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    settings = load_fact_settings()
    if args.command == "fact-auditor-case":
        from packages.fact_auditor.ai import FactReviewAI
        from packages.fact_auditor.engine import FactReviewEngine
        case = json.loads(Path(args.input).read_text(encoding="utf-8"))
        original = str(case.get("original_text") or "")
        result = FactReviewEngine(FactReviewAI(settings), max_questions=settings.max_search_questions).review(
            title=str(case.get("title") or ""), content=str(case["content"]),
            original_loader=lambda: {"status": "available" if original else "unavailable", "text": original,
                "url": str(case.get("original_url") or ""), "origin": "offline_case", "reason": "测试未提供原文" if not original else ""},
            source_item_id=str(case.get("source_item_id") or ""),
        )
        output = json.dumps(result, ensure_ascii=False, indent=2)
        if args.output:
            Path(args.output).write_text(output + "\n", encoding="utf-8")
        print(output)
        return 1 if result["status"] == "failed" else 0
    from packages.common.storage import load_storage_settings
    from packages.fact_auditor.repository import create_fact_review_repository
    from packages.fact_auditor.worker import FactAuditorWorker
    worker = FactAuditorWorker(create_fact_review_repository(load_storage_settings().sqlite_path), settings)
    if args.once:
        result = worker.run_once()
        print(json.dumps(result or {"status": "idle"}, ensure_ascii=False))
        return 1 if result and result["status"] == "failed" else 0
    worker.run_forever()
    return 0


def auditor_init_db_command(args: argparse.Namespace) -> int:
    from packages.auditor import create_auditor_repository

    repository = create_auditor_repository(None)
    repository.init_schema()
    print("[odaily] auditor database schema initialized")
    return 0


def auditor_worker_command(args: argparse.Namespace) -> int:
    from packages.auditor import AuditorWorker, create_auditor_repository

    repository = create_auditor_repository(None)
    settings = load_auditor_settings()
    worker = AuditorWorker(repository=repository, settings=settings)
    if args.once:
        result = worker.run_once()
        print(
            "[odaily] auditor once "
            f"processed={result.processed} passed={result.passed} flagged={result.flagged} "
            f"failed={result.failed} message={result.message}"
        )
        return result.exit_code
    worker.run_forever()
    return 0


def writing_review_report_command(args: argparse.Namespace) -> int:
    from packages.common.storage import load_storage_settings
    from packages.writing_review import (
        WRITING_REVIEW_PROMPT_VERSION,
        build_writing_review_client,
        default_window,
        generate_writing_review_report,
        load_ai_written_items,
        write_report_files,
    )

    if args.hours <= 0 or args.hours > 24 * 30:
        raise ValueError("--hours must be greater than 0 and no more than 720")
    if args.limit is not None and args.limit < 1:
        raise ValueError("--limit must be >= 1")

    database_path = Path(args.path).expanduser().resolve() if args.path else load_storage_settings().sqlite_path
    since, until = default_window(args.hours)
    items = load_ai_written_items(database_path, since=since, until=until, limit=args.limit)

    settings = load_auditor_settings()
    configured_model = os.getenv("WRITING_REVIEW_MODEL") or settings.model
    model = args.model or configured_model
    if items:
        client, _, reasoning_effort = build_writing_review_client(settings)
        report = generate_writing_review_report(
            items,
            client=client,
            model=model,
            since=since,
            until=until,
            lookback_hours=args.hours,
            reasoning_effort=reasoning_effort,
        )
    else:
        from packages.writing_review.report import WritingReviewReport

        report = WritingReviewReport(
            generated_at=datetime.now(UTC).isoformat(timespec="seconds"),
            since=since.isoformat(timespec="seconds"),
            until=until.isoformat(timespec="seconds"),
            lookback_hours=args.hours,
            model=model,
            prompt_version=WRITING_REVIEW_PROMPT_VERSION,
            items=[],
        )

    output_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else get_paths().exports_dir / "writing_review"
    markdown_path, json_path = write_report_files(report, output_dir)
    print(
        json.dumps(
            {
                "items": len(report.items),
                "counts": report.counts,
                "markdown": str(markdown_path),
                "json": str(json_path),
                "database": str(database_path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def maintenance_cleanup_command(args: argparse.Namespace) -> int:
    from packages.maintenance import create_maintenance_repository

    if args.retention_days < 1 or args.feedback_retention_days < 1 or args.completed_field_retention_days < 1:
        raise ValueError("retention day values must be >= 1")
    repository = create_maintenance_repository(None)
    result = repository.cleanup(
        dry_run=not args.execute,
        retention_days=args.retention_days,
        feedback_retention_days=args.feedback_retention_days,
        completed_field_retention_days=args.completed_field_retention_days,
    )
    mode = "execute" if args.execute else "dry-run"
    print(
        "[odaily] maintenance cleanup "
        f"mode={mode} retention_days={result.retention_days} "
        f"feedback_retention_days={result.feedback_retention_days} "
        f"completed_field_retention_days={result.completed_field_retention_days}"
    )
    for name, count in sorted(result.deleted.items()):
        print(f"delete\t{name}\t{count}")
    for name, count in sorted(result.cleared.items()):
        print(f"clear\t{name}\t{count}")
    return 0


def search_cache_maintenance_command(args: argparse.Namespace) -> int:
    from packages.x_processing.searcher import SearchCache

    if args.compact and not args.execute:
        raise ValueError("--compact requires --execute")
    paths = get_paths()
    cache_path = Path(args.path).expanduser().resolve() if args.path else paths.searcher_cache_path
    if cache_path is None:
        raise ValueError("searcher cache path is not configured")
    before_bytes = cache_path.stat().st_size if cache_path.exists() else 0
    result = SearchCache(cache_path).maintain(
        dry_run=not args.execute,
        short_retention_days=args.short_retention_days,
        reference_retention_days=args.reference_retention_days,
        convert_legacy=True,
        compact=args.compact,
    )
    after_bytes = cache_path.stat().st_size if cache_path.exists() else 0
    print(
        "[odaily] search cache maintenance "
        f"mode={'execute' if args.execute else 'dry-run'} path={cache_path} "
        f"short_retention_days={args.short_retention_days} "
        f"reference_retention_days={args.reference_retention_days} "
        f"deleted_documents={result.deleted_documents} "
        f"deleted_embeddings={result.deleted_embeddings} "
        f"converted_embeddings={result.converted_embeddings} "
        f"compacted={result.compacted} before_bytes={before_bytes} after_bytes={after_bytes}"
    )
    return 0


def storage_backup_command(args: argparse.Namespace) -> int:
    from dataclasses import asdict

    from packages.common.sqlite_backup import create_sqlite_backup
    from packages.common.storage import load_hyperliquid_storage_path, load_storage_settings

    settings = load_storage_settings()
    if settings.backend != "sqlite":
        raise ValueError("storage-backup requires ODAILY_STORAGE_BACKEND=sqlite")
    destination = args.destination.expanduser().resolve()
    primary_manifest = create_sqlite_backup(settings.sqlite_path, destination)
    hyperliquid_destination = destination.with_name(
        f"{destination.stem}-hyperliquid{destination.suffix}"
    )
    hyperliquid_manifest = create_sqlite_backup(load_hyperliquid_storage_path(), hyperliquid_destination)
    print(json.dumps({"primary": asdict(primary_manifest), "hyperliquid": asdict(hyperliquid_manifest)},
                     ensure_ascii=False, indent=2))
    return 0


def storage_import_legacy_command(args: argparse.Namespace) -> int:
    from packages.common.legacy_database_import import import_legacy_database

    if args.truncate and not args.execute:
        raise ValueError("--truncate requires --execute")
    results = import_legacy_database(
        execute=args.execute,
        truncate=args.truncate,
        batch_size=args.batch_size,
        sample_rows_per_table=args.sample_rows_per_table,
    )
    for item in results:
        print(
            f"{item.table}\tsource={item.source_rows}\timported={item.imported_rows}"
            f"\tdestination={item.destination_rows}\tcolumns={len(item.shared_columns)}"
        )
    print(f"[odaily] legacy database import mode={'execute' if args.execute else 'preflight'} tables={len(results)}")
    return 0


def gate_market_command(args: argparse.Namespace) -> int:
    from packages.gate_market_broadcast import (
        GateMarketBroadcastService,
        GateMarketStore,
        load_gate_market_settings,
    )

    settings = load_gate_market_settings()
    store = GateMarketStore(settings.database_path)
    store.initialize()
    action = args.gate_market_action
    if action == "init-db":
        print(f"[gate-market] initialized db={settings.database_path}")
        return 0
    if action == "status":
        print(json.dumps(store.dashboard(), ensure_ascii=False, indent=2))
        return 0
    if action == "set-mode":
        mode = store.set_mode(args.mode)
        print(f"[gate-market] mode={mode}")
        return 0
    if action == "set-threshold":
        config = store.set_threshold(args.symbol, args.threshold)
        print(
            f"[gate-market] symbol={config.symbol} threshold={config.threshold_text} "
            "state=reset"
        )
        return 0

    service = GateMarketBroadcastService(settings=settings, store=store)
    if action == "run":
        if args.once:
            print(json.dumps(service.run_once(), ensure_ascii=False, indent=2))
            return 0
        service.run_forever()
        return 0
    if action == "backtest":
        if args.days < 1 or args.days > 365:
            raise ValueError("--days must be between 1 and 365")
        print(json.dumps(service.backtest(days=args.days), ensure_ascii=False, indent=2))
        return 0
    raise ValueError(f"Unknown gate-market action: {action}")


def stock_market_command(args: argparse.Namespace) -> int:
    from packages.stock_market_broadcast import (
        StockMarketBroadcastService,
        StockMarketStore,
        load_stock_market_settings,
    )

    settings = load_stock_market_settings()
    store = StockMarketStore(settings.database_path)
    store.initialize()
    action = args.stock_market_action
    if action == "init-db":
        print(f"[stock-market] initialized db={settings.database_path}")
        return 0
    if action == "status":
        print(json.dumps(store.dashboard(), ensure_ascii=False, indent=2))
        return 0

    service = StockMarketBroadcastService(settings=settings, store=store)
    if args.once:
        print(json.dumps(service.run_once(), ensure_ascii=False, indent=2))
        return 0
    service.run_forever()
    return 0


def macro_newsflash_command(args: argparse.Namespace) -> int:
    from dataclasses import replace

    from packages.macro_newsflash import (
        MacroNewsflashStore,
        MacroNewsflashWorker,
        load_macro_newsflash_settings,
    )

    settings = load_macro_newsflash_settings()
    if args.macro_newsflash_action == "run" and args.interval is not None:
        if args.interval < 10:
            raise ValueError("--interval must be at least 10 seconds")
        settings = replace(settings, poll_interval_seconds=args.interval)
    store = MacroNewsflashStore(settings.database_path)
    store.initialize()
    action = args.macro_newsflash_action
    if action == "init-db":
        print(f"[macro-newsflash] initialized db={settings.database_path}")
        return 0
    if action == "status":
        print(json.dumps(store.dashboard(), ensure_ascii=False, indent=2))
        return 0
    if args.publish_latest and not args.once:
        raise ValueError("--publish-latest is only allowed with --once")
    worker = MacroNewsflashWorker(settings=settings, store=store)
    if args.once:
        print(json.dumps(worker.run_once(publish_latest=args.publish_latest), ensure_ascii=False, indent=2))
        return 0
    worker.run_forever()
    return 0


def jin10_scheduled_command(args: argparse.Namespace) -> int:
    import signal
    from datetime import UTC, datetime

    from packages.common.config import load_x_processing_settings
    from packages.jin10_scheduled.store import ScheduledJin10Store
    from packages.jin10_scheduled.worker import ScheduledJin10Worker

    store = ScheduledJin10Store()
    if args.jin10_scheduled_action == "status":
        print(json.dumps(store.dashboard(datetime.now(UTC)), ensure_ascii=False, indent=2))
        return 0
    store.initialize()
    if args.jin10_scheduled_action == "run":
        worker = ScheduledJin10Worker(store, load_x_processing_settings())
        signal.signal(signal.SIGTERM, lambda *_: worker.stopped.set())
        signal.signal(signal.SIGINT, lambda *_: worker.stopped.set())
        worker.run_forever()
    return 0


def predict_market_command(args: argparse.Namespace) -> int:
    from dataclasses import replace

    from packages.predict_market_discovery import (
        PredictMarketStore,
        PredictMarketWorker,
        load_predict_market_settings,
    )

    settings = load_predict_market_settings()
    action = args.predict_market_action
    if action == "run" and args.interval is not None:
        if args.interval < 60:
            raise ValueError("--interval must be at least 60 seconds")
        settings = replace(settings, poll_interval_seconds=args.interval)
    store = PredictMarketStore(settings.database_path)
    store.initialize()
    if action == "init-db":
        print(f"[predict-market] initialized db={settings.database_path}")
        return 0
    if action == "status":
        print(json.dumps(store.dashboard(), ensure_ascii=False, indent=2))
        return 0
    worker = PredictMarketWorker(settings=settings, store=store)
    if args.once:
        print(json.dumps(worker.run_once(), ensure_ascii=False, indent=2))
        return 0
    worker.run_forever()
    return 0


def predict_html_command(args: argparse.Namespace) -> int:
    from packages.predict_market_discovery.html_worker import database_path, run_forever, run_once
    from packages.predict_market_discovery.html_dashboard import dashboard

    if args.predict_html_action == "status":
        print(json.dumps(dashboard(database_path()), ensure_ascii=False, indent=2))
    elif args.once:
        print(json.dumps(run_once(send=not args.dry_run), ensure_ascii=False, indent=2))
    elif args.dry_run:
        raise ValueError("--dry-run requires --once")
    else:
        run_forever()
    return 0


def meme_command(args: argparse.Namespace) -> int:
    if args.meme_action == "scan":
        from packages.meme_scanner import scanner

        return scanner.run(args)
    if args.meme_action == "quote-audit":
        from packages.meme_scanner import quote_audit

        return quote_audit.run(args)
    if args.meme_action == "fomo-login":
        from packages.meme_scanner import fomo_login

        return fomo_login.run(args)
    if args.meme_action == "bloomberg-read":
        from packages.meme_scanner import bloomberg_reader

        return bloomberg_reader.run(args)
    if args.meme_action == "tg-watch":
        from packages.meme_scanner import tg_watcher

        return asyncio.run(tg_watcher.run(args))
    if args.meme_action == "tg-discover":
        from packages.meme_scanner import discovery

        return asyncio.run(discovery.run(args))
    if args.meme_action == "grok-narrative":
        from packages.meme_scanner import grok_routine

        return grok_routine.run(args)
    raise ValueError(f"Unknown meme action: {args.meme_action}")


def okx_stock_brief_command(args: argparse.Namespace) -> int:
    from packages.okx_stock_brief import OKXPublicClient, _default_as_of_date, generate_brief

    result = generate_brief(
        OKXPublicClient(),
        as_of_date=args.as_of_date or _default_as_of_date(),
    )
    if args.json:
        print(json.dumps(result.to_json(), ensure_ascii=False, indent=2))
    else:
        print(result.render())
    return 0


def msx_notices_command(args: argparse.Namespace) -> int:
    from packages.msx_notice import MSXNoticeClient

    client = MSXNoticeClient(api_base_url=args.api_base_url) if args.api_base_url else MSXNoticeClient()
    total, notices = client.fetch_page(
        page_index=args.page_index,
        page_size=args.page_size,
        sub_type=args.sub_type,
        include_content=not args.list_only,
    )
    payload = {
        "total": total,
        "page_index": args.page_index,
        "page_size": args.page_size,
        "notices": [notice.to_json() for notice in notices],
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for notice in notices:
            print(f"# {notice.title}")
            print(f"{notice.published_at} | {notice.category} | {notice.detail_url}")
            if notice.content:
                print(f"\n{notice.content}")
            print()
    return 0


def msx_notice_worker_command(args: argparse.Namespace) -> int:
    from packages.local_pipeline import LocalPipelineClient
    from packages.msx_notice import MSXNoticeClient
    from packages.msx_notice_worker import MSXNoticeWorker

    client = MSXNoticeClient(api_base_url=args.api_base_url) if args.api_base_url else MSXNoticeClient()
    worker = MSXNoticeWorker(
        client=client,
        pipeline_client=LocalPipelineClient(),
        interval_seconds=args.interval_seconds,
        page_size=args.page_size,
    )
    if args.once:
        stats = worker.run_once()
        print(
            "[odaily] MSX notice once completed. "
            f"status={stats.status} candidates={stats.candidate_count} "
            f"seeded={stats.seeded_count} new={stats.new_count} saved={stats.saved_count}"
        )
        return 0 if stats.status == "success" else 1
    worker.run_forever()
    return 0


def main() -> int:
    args = parse_args()
    try:
        if args.command == "run-once":
            return run_once_command(args)
        if args.command == "run-worker":
            return run_worker_command(args)
        if args.command == "x-init-db":
            return x_init_db_command(args)
        if args.command == "console-grant-admin":
            return console_grant_admin_command(args)
        if args.command == "console-revoke-admin":
            return console_revoke_admin_command(args)
        if args.command == "console-list-admins":
            return console_list_admins_command(args)
        if args.command == "editor-plugin-init-db":
            return editor_plugin_init_command(args)
        if args.command == "editor-plugin-grant-user":
            return editor_plugin_grant_user_command(args)
        if args.command == "editor-plugin-revoke-user":
            return editor_plugin_revoke_user_command(args)
        if args.command == "editor-plugin-list-users":
            return editor_plugin_list_users_command(args)
        if args.command == "editor-plugin-api-server":
            return editor_plugin_api_server_command(args)
        if args.command == "x-agent-feed-api-server":
            from packages.x_agent_feed.service import run_server
            run_server(args.host, args.port)
            return 0
        if args.command == "editor-plugin-local-feed-status":
            return editor_plugin_local_feed_status_command(args)
        if args.command == "local-pipeline-server":
            return local_pipeline_server_command(args)
        if args.command == "local-classifier-server":
            return local_classifier_server_command(args)
        if args.command == "equity-jury-server":
            return equity_jury_server_command(args)
        if args.command == "ai-text-self-upgrade-replay":
            return ai_text_self_upgrade_replay_command(args)
        if args.command == "local-pipeline-skip-legacy":
            return local_pipeline_skip_legacy_command(args)
        if args.command == "local-pipeline-exhaust":
            return local_pipeline_exhaust_command(args)
        if args.command == "x-capture-worker":
            return x_capture_worker_command(args)
        if args.command == "telegram-channels-worker":
            from packages.telegram_channels import run_telegram_channels
            asyncio.run(run_telegram_channels())
            return 0
        if args.command == "hottopic-worker":
            return hottopic_worker_command(args)
        if args.command == "x-agent-investment-leads-worker":
            return x_agent_investment_leads_worker_command(args)
        if args.command == "x-agent-import-screening":
            return x_agent_import_screening_command(args)
        if args.command == "x-agent-retry-failed":
            return x_agent_retry_failed_command(args)
        if args.command == "x-agent-backfill":
            return x_agent_backfill_command(args)
        if args.command == "x-agent-account-audit":
            return x_agent_account_audit_command(args)
        if args.command == "binance-square-init-db":
            return binance_square_init_db_command(args)
        if args.command == "binance-square-worker":
            return binance_square_worker_command(args)
        if args.command == "non-mainstream-media-init-db":
            return non_mainstream_media_init_db_command(args)
        if args.command == "non-mainstream-media-worker":
            return non_mainstream_media_worker_command(args)
        if args.command == "telegram-discovery-worker":
            return telegram_discovery_worker_command(args)
        if args.command == "external-media-alert-init-db":
            return external_media_alert_init_db_command(args)
        if args.command == "external-media-alert-worker":
            return external_media_alert_worker_command(args)
        if args.command == "external-media-alert-fetcher":
            return external_media_alert_fetcher_command(args)
        if args.command == "jin10-init-db":
            return jin10_init_db_command(args)
        if args.command == "jin10-monitor-worker":
            return jin10_monitor_worker_command(args)
        if args.command == "x-process-init-db":
            return x_process_init_db_command(args)
        if args.command == "x-process-publish-prompt-version":
            return x_process_publish_prompt_version_command(args)
        if args.command == "x-process-publish-chain-title-policy":
            return x_process_publish_chain_title_policy_command(args)
        if args.command == "publisher-init-config":
            return publisher_init_config_command(args)
        if args.command == "x-process-worker":
            return x_process_worker_command(args)
        if args.command == "competitor-init-db":
            return competitor_init_db_command(args)
        if args.command == "competitor-prune-excluded-events":
            return competitor_prune_excluded_events_command(args)
        if args.command == "competitor-prune-orphan-events":
            return competitor_prune_orphan_events_command(args)
        if args.command == "competitor-repair-newsflash-time":
            return competitor_repair_newsflash_time_command(args)
        if args.command == "competitor-monitor-worker":
            return competitor_monitor_worker_command(args)
        if args.command == "newsflash-ops-init-db":
            return newsflash_ops_init_db_command(args)
        if args.command == "newsflash-ops-import-xlsx":
            return newsflash_ops_import_xlsx_command(args)
        if args.command == "newsflash-ops-seed-confirmed-week":
            return newsflash_ops_seed_confirmed_week_command(args)
        if args.command == "hyperliquid-news":
            from packages.hyperliquid_news.commands import run_command
            return run_command(args)
        if args.command == "whale-watch-init-db":
            return whale_watch_init_db_command(args)
        if args.command == "whale-watch-worker":
            return whale_watch_worker_command(args)
        if args.command == "whale-watch-list-addresses":
            return whale_watch_list_addresses_command(args)
        if args.command == "whale-watch-delete-addresses":
            return whale_watch_delete_addresses_command(args)
        if args.command == "pipeline-supervisor":
            return pipeline_supervisor_command(args)
        if args.command == "telegram-test":
            return telegram_test_command(args)
        if args.command == "telegram-create-topic":
            return telegram_create_topic_command(args)
        if args.command == "writer3-init-db":
            return writer3_init_db_command(args)
        if args.command == "writer3-backfill-odaily":
            return writer3_backfill_odaily_command(args)
        if args.command == "writer3-sync-index":
            return writer3_sync_index_command(args)
        if args.command == "writer3-worker":
            return writer3_worker_command(args)
        if args.command == "business-telegram-worker":
            from packages.business_news.worker import run_business_telegram_worker

            return run_business_telegram_worker()
        if args.command == "business-telegram-login-telethon":
            from packages.business_news.telethon_ack import login_business_telethon_session

            return asyncio.run(
                login_business_telethon_session(
                    session_path=args.session,
                    proxy=args.proxy,
                )
            )
        if args.command == "writer3-reset-task":
            return writer3_reset_task_command(args)
        if args.command == "auditor-init-db":
            return auditor_init_db_command(args)
        if args.command == "auditor-worker":
            return auditor_worker_command(args)
        if args.command == "post-dedup-worker":
            from packages.post_dedup import run_worker

            return run_worker(once=args.once)
        if args.command in {"fact-auditor-worker", "fact-auditor-case", "fact-auditor-retry"}:
            return fact_auditor_command(args)
        if args.command == "writing-review-report":
            return writing_review_report_command(args)
        if args.command == "maintenance-cleanup":
            return maintenance_cleanup_command(args)
        if args.command == "search-cache-maintenance":
            return search_cache_maintenance_command(args)
        if args.command == "storage-backup":
            return storage_backup_command(args)
        if args.command == "storage-import-legacy":
            return storage_import_legacy_command(args)
        if args.command == "gate-market":
            return gate_market_command(args)
        if args.command == "stock-market":
            return stock_market_command(args)
        if args.command == "macro-newsflash":
            return macro_newsflash_command(args)
        if args.command == "jin10-scheduled":
            return jin10_scheduled_command(args)
        if args.command == "predict-market":
            return predict_market_command(args)
        if args.command == "predict-html":
            return predict_html_command(args)
        if args.command == "meme":
            return meme_command(args)
        if args.command == "okx-stock-brief":
            return okx_stock_brief_command(args)
        if args.command == "msx-notices":
            return msx_notices_command(args)
        if args.command == "msx-notice-worker":
            return msx_notice_worker_command(args)
        if args.command == "doctor":
            return doctor_command(args)
    except Exception as exc:
        traceback.print_exc()
        print(f"[odaily] error: {exc}", file=sys.stderr)
        return 1
    raise ValueError(f"Unknown command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
