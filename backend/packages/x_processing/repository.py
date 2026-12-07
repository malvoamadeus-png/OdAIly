from __future__ import annotations

from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Protocol

from packages.common.pipeline_schema import (
    CONSOLE_AUTH_SCHEMA_SQL,
    COMPETITOR_FILTER_SCHEMA_SQL,
    NEWSFLASH_EVENT_SCHEMA_SQL,
    PIPELINE_MONITORING_SCHEMA_SQL,
)
from packages.common.pg_native import PostgresMigration, apply_schema_migrations, connect_postgres, postgres_transaction
from packages.common.storage import load_storage_settings
from packages.system_observability.postgres_schema import SourceStateTriggerSpec, ensure_source_state_schema, install_source_state_trigger

from .models import (
    ACTIVE_CANDIDATE_TTL,
    AI_SOURCE,
    COMPETITOR_SOURCES,
    EVENT_TRACKING_SOURCE,
    HYPERLIQUID_SOURCE,
    JIN10_SOURCE,
    MAINSTREAM_MEDIA_SOURCE,
    MSX_SOURCE,
    NEWS_TYPES,
    NON_MAINSTREAM_MEDIA_SOURCE,
    ODAILY_REFERENCE_SOURCE,
    PUBLISHER_CATEGORIES,
    PUBLISHER_CHANNEL_KEYS,
    PUBLISHER_DECISIONS,
    PROMPT_KEY_BY_NEWS_TYPE,
    PROCESSING_SOURCES,
    SEARCH_FIRST_SOURCES,
    STAGE_SPECS,
    WRITE_STAGE_SOURCES,
    NewsType,
    PipelineRecord,
    PublisherChannelRecord,
    PublisherSettingsRecord,
    ProcessingStage,
    PromptTemplateVersion,
    TaskRecord,
)
from .searcher import SearchDocument, content_hash

CRYPTO_SEARCH_FIRST_SOURCES = {*COMPETITOR_SOURCES, NON_MAINSTREAM_MEDIA_SOURCE, MSX_SOURCE}

TASK_SOURCE_STATE_TRIGGER = SourceStateTriggerSpec(
    schema="main",
    table="tasks",
    row_id_columns=("id",),
    payload_columns=(
        "source", "source_item_id", "source_url", "title", "content", "status",
        "created_at", "updated_at", "metadata", "raw_payload",
    ),
)
PIPELINE_SOURCE_STATE_TRIGGER = SourceStateTriggerSpec(
    schema="main",
    table="x_task_pipeline",
    row_id_columns=("task_id",),
    payload_columns=(
        "news_type", "candidate_id", "judge_model", "judge_output", "judge_completed_at",
        "search_result", "search_completed_at", "prompt_template_key", "prompt_version_id",
        "writer_feature_mode_enabled", "writer_model", "writer_output", "draft_title",
        "draft_content", "write_completed_at", "final_title", "final_content",
        "format_completed_at", "publisher_channel", "publisher_model", "publisher_category",
        "publisher_decision", "publisher_reason_code", "publisher_output", "publisher_decided_at",
        "publish_completed_at", "push_result", "telegram_result", "last_error", "updated_at",
    ),
)
TASK_SOURCE_STATE_CHECKSUM = sha256(
    repr((TASK_SOURCE_STATE_TRIGGER, PIPELINE_SOURCE_STATE_TRIGGER)).encode("utf-8")
).hexdigest()


def _install_task_source_state_trigger(connection) -> None:
    ensure_source_state_schema(connection)
    install_source_state_trigger(connection, TASK_SOURCE_STATE_TRIGGER)
    install_source_state_trigger(connection, PIPELINE_SOURCE_STATE_TRIGGER)


def _task_has_x_ai_source_label(task: TaskRecord) -> bool:
    return task.source == "x" and bool((task.metadata or {}).get("x_account_is_ai_source"))


TASK_NOTIFY_CHANNEL = "x_task_queue_changed"
PROMPT_NOTIFY_CHANNEL = "prompt_config_changed"

LEGACY_SKIP_UNFINISHED_STATUSES = [
    "pending",
    "judged",
    "searched",
    "classified",
    "deduped",
    "written",
    "publisher_pending",
    "judging",
    "classifying",
    "deduping",
    "writing",
    "formatting",
    "publishing",
    "notifying",
]

LEGACY_SKIP_SOURCES = [
    "x",
    "binance_square",
    "blockbeats",
    "panews",
    "jinse",
    "non_mainstream_media",
    MSX_SOURCE,
    "ai_source",
    "mainstream_media",
    "external_media_alert",
    "ai_source_alert",
    "jin10",
]


PROMPT_DOCS_DIR = "docs/OdAIly代码与整体设计"

PROMPT_SEEDS: dict[str, tuple[str, str, str]] = {
    "hyperliquid_writer": ("Hyperliquid监测快讯", f"{PROMPT_DOCS_DIR}/Hyperliquid快讯模板.txt", "dedicated structured Hyperliquid writer"),
    "hyperliquid_position_writer": ("Hyperliquid · 大仓持仓变化", f"{PROMPT_DOCS_DIR}/Hyperliquid大仓变化Prompt.txt", "Hyperliquid position size and action"),
    "hyperliquid_large_pnl_writer": ("Hyperliquid · 单资产浮盈亏变化", f"{PROMPT_DOCS_DIR}/Hyperliquid单资产盈亏Prompt.txt", "Hyperliquid large floating PnL change"),
    "hyperliquid_asset_performance_writer": ("Hyperliquid · 单资产交易表现", f"{PROMPT_DOCS_DIR}/Hyperliquid资产表现Prompt.txt", "Hyperliquid asset win rate and net trading profit"),
    "hyperliquid_account_result_writer": ("Hyperliquid · 账户盈亏与操作", f"{PROMPT_DOCS_DIR}/Hyperliquid账户盈亏Prompt.txt", "Hyperliquid account profit/loss and action"),
    "hyperliquid_reversal_writer": ("Hyperliquid · 大仓反手", f"{PROMPT_DOCS_DIR}/Hyperliquid大仓反手Prompt.txt", "Hyperliquid position reversal"),
    "hyperliquid_giveback_writer": ("Hyperliquid · 浮盈回吐与盈亏转换", f"{PROMPT_DOCS_DIR}/Hyperliquid浮盈回吐Prompt.txt", "Hyperliquid floating profit giveback and sign change"),
    "hyperliquid_loss_addition_writer": ("Hyperliquid · 浮亏中继续加仓", f"{PROMPT_DOCS_DIR}/Hyperliquid亏损加仓Prompt.txt", "Hyperliquid adding to a losing position"),
    "hyperliquid_realized_writer": ("Hyperliquid · 大额平仓盈亏兑现", f"{PROMPT_DOCS_DIR}/Hyperliquid平仓兑现Prompt.txt", "Hyperliquid realized PnL"),
    "hyperliquid_liquidation_writer": ("Hyperliquid · 清算距离与实际清算", f"{PROMPT_DOCS_DIR}/Hyperliquid清算Prompt.txt", "Hyperliquid liquidation distance and execution"),
    "hyperliquid_divergence_writer": ("Hyperliquid · 同资产多空分歧", f"{PROMPT_DOCS_DIR}/Hyperliquid多空分歧Prompt.txt", "Hyperliquid address position divergence"),
    "hyperliquid_new_address_writer": ("Hyperliquid · 新观察地址建仓", f"{PROMPT_DOCS_DIR}/Hyperliquid新观察地址Prompt.txt", "Hyperliquid newly observed address position"),
    "x_regular_writer": ("X 常规快讯", f"{PROMPT_DOCS_DIR}/常规快讯模板.txt", "initial regular writer template"),
    "x_onchain_writer": ("X 链上快讯", f"{PROMPT_DOCS_DIR}/链上快讯模板.txt", "initial onchain writer template"),
    "x_funding_writer": ("X 融资快讯", f"{PROMPT_DOCS_DIR}/融资快讯模板.txt", "initial funding writer template"),
    "non_mainstream_media_writer": (
        "外媒快讯（旧）",
        f"{PROMPT_DOCS_DIR}/外媒模板.txt",
        "initial non-mainstream media writer template",
    ),
    "mainstream_media_writer": (
        "外媒快讯",
        f"{PROMPT_DOCS_DIR}/主流外媒快讯模板.txt",
        "initial mainstream media writer template",
    ),
    "msx_notice_writer": (
        "MSX公告快讯",
        f"{PROMPT_DOCS_DIR}/MSX公告快讯模板.txt",
        "initial MSX notice writer template",
    ),
    "external_media_alert_domain_judge": (
        "外媒标题领域判断",
        f"{PROMPT_DOCS_DIR}/外媒标题领域判断模板.txt",
        "initial external media alert domain judge template",
    ),
    "bloomberg_alert_domain_judge": (
        "Bloomberg 标题主题判断",
        f"{PROMPT_DOCS_DIR}/Bloomberg标题主题判断模板.txt",
        "Bloomberg alert topic eligibility and multi-label classification",
    ),
    "jin10_judge": (
        "判断者-金十",
        f"{PROMPT_DOCS_DIR}/判断者-金十模板.txt",
        "initial Jin10 judge template",
    ),
}

PROMPT_FEATURE_MODE_DEFAULTS: dict[str, bool] = {
    "x_onchain_writer": True,
}

DEFAULT_FEATURE_MODE_TEXT = """【标题风格】

当开启特色模式时，标题优先以以下风格撰写：

1. 结果前置型

    当新闻存在以下“结果型信息”时，可优先将结果前置，但不得添加主观情绪词、过度夸张、改变事实因果：

    创历史新高、成交量激增、持仓激增、门槛降低、限制解除、权限开放、单日大额盈利、大额爆仓

    标题结构调整为：

    【结果/变化】+【主体】+【具体事件】

    结果前置只调整信息顺序，不得牺牲主体关键身份或事件来源。若主体因治理提案、财库提取、解锁接收、
    项目方/基金会关联、黑客身份、私募地址等事实获得新闻价值，标题必须保留该身份，不得弱化为“某地址”。

    优秀示例：

    - 创历史新高，Strategy 旗下 STRC 单日成交额达15.3亿美元
    - 门槛逐步降低，Hyperliquid 开放更多永续 DEX 部署空间
2. 强调“变化方向”而不是“动作本身”

    标题应优先突出：“变化后的结果”，而非“主体动作”本身。变化永远比动作更有传播性。

    低水平示例：

    - Hyperliquid HIP-3文档更新：50万HYPE质押门槛将逐步降低

    高水平示例：

    - Hyperliquid 部署永续 DEX门槛降低，HIP-3文档更新后将从50万HYPE逐步下调
3. 主体特征放大型

    当主体存在显著特征时：超高胜率、长期持仓、超大额交易、黑客身份、OG身份、巨额资产规模、极端交易风格

    优秀示例：

    - 持有ETH 11年后卖出，某巨鲸出售3000枚ETH
    - 单场购入百万美元结果份额，新生巨豪建仓40万美元XX战胜XX

    禁止：虚构主体特征、推断主体动机、使用情绪化形容词

【可选的表达优化】
如果标题前后两个分句出现相同核心名词，可在不改变事实含义的前提下考虑改用更自然的动词或表达，避免重复。例如前句已使用“空头持仓”，后句可考虑使用“做空 BTC、ETH”。该规则不是强制要求，只有在改写自然且术语含义保持准确时才采用。"""

CHAIN_OPERATION_TITLE_RULES = """【链上操作标题的主体要求】
以下要求适用于标准模式和特色模式，也适用于金额、结果或主体特征前置的标题：
- 描述链上操作或持仓开平仓时，标题必须明确写出实际操作主体，并使用原文或结构化事实支持的名称、地址标签或地址。
- 只能确认是地址执行操作时，写“某地址”或材料中的具体地址；不得省略操作主体，也不得仅凭地址推断“交易员”“巨鲸”等身份。"""

CHAIN_POSITION_FEATURE_MODE_RULES = """【单笔链上仓位操作的特色模式门槛】
- 单笔仓位价值以持仓价值或名义敞口判断，不以保证金或杠杆倍数判断。
- 仓位价值低于1000万美元时，不得实际采用特色模式；标题按“操作主体 + 操作行为”组织，再补充数量、资产、方向、杠杆、时间及仓位价值等信息，并将 feature_mode_applied 设为 false。
- 仓位价值达到1000万美元时，才允许特色模式前置金额、结果或主体特征；是否采用仍取决于能否让标题更清楚。无论采用与否，操作主体都必须保留。
- 材料没有提供仓位价值时，不得用保证金、杠杆倍数或交易数量自行替代门槛判断。"""

CHAIN_ONCHAIN_TITLE_POLICY = f"""{CHAIN_OPERATION_TITLE_RULES}

【单笔链上仓位操作的特色模式适用条件】
仅当特色模式开启、材料明确提供单笔仓位价值且该价值达到1000万美元时，才允许实际采用特色模式前置金额、结果或主体特征。门槛按持仓价值或名义敞口判断，不按保证金或杠杆倍数判断；低于门槛或仓位价值缺失时，使用“操作主体 + 操作行为”的直接标题，并将 feature_mode_applied 设为 false。"""


def _append_prompt_text(current: str, appendix: str) -> str:
    normalized_appendix = appendix.strip()
    if not normalized_appendix or normalized_appendix in current:
        return current
    separator = "\n\n" if current and not current.endswith("\n") else "\n" if current else ""
    return f"{current}{separator}{normalized_appendix}"


def _default_feature_mode_text(template_key: str) -> str:
    if template_key != "x_onchain_writer":
        return DEFAULT_FEATURE_MODE_TEXT
    return _append_prompt_text(
        _append_prompt_text(DEFAULT_FEATURE_MODE_TEXT, CHAIN_OPERATION_TITLE_RULES),
        CHAIN_POSITION_FEATURE_MODE_RULES,
    )


PUBLISHER_SETTINGS_DEFAULT = {
    "singleton_key": "global",
    "enabled": True,
    "timezone": "Asia/Shanghai",
    "window_start_local": "00:01",
    "window_end_local": "07:30",
}

PUBLISHER_CHANNEL_DEFAULTS: tuple[tuple[str, str, bool], ...] = (
    ("external_media", "外媒", True),
    ("x", "X", False),
    ("competitor", "竞品", False),
    ("jin10", "金十", False),
)


class XProcessingRepository(Protocol):
    def claim_task(self, stage: ProcessingStage, *, worker_id: str, lock_seconds: int = 300) -> TaskRecord | None: ...
    def claim_task_by_id(
        self,
        stage: ProcessingStage,
        *,
        task_id: int,
        worker_id: str,
        lock_seconds: int = 300,
    ) -> TaskRecord | None: ...
    def is_event_tracking_cancelled(self, task_id: int) -> bool: ...
    def get_pipeline(self, task_id: int) -> PipelineRecord: ...
    def get_active_prompt(self, template_key: str) -> PromptTemplateVersion: ...
    def append_prompt_version(
        self,
        *,
        template_key: str,
        appendix: str,
        note: str,
    ) -> tuple[PromptTemplateVersion, bool]: ...
    def replace_prompt_version(
        self, *, template_key: str, expected_version_id: int, expected_content_sha256: str,
        content: str, note: str,
    ) -> PromptTemplateVersion: ...
    def publish_prompt_policy(
        self,
        *,
        template_key: str,
        prompt_appendix: str,
        feature_mode_appendix: str,
        note: str,
    ) -> tuple[PromptTemplateVersion, bool, bool]: ...
    def complete_judge(
        self,
        task_id: int,
        *,
        news_type: NewsType,
        model: str,
        raw_output: str,
        rule_set: str | None = None,
        rule_version: str | None = None,
    ) -> None: ...
    def complete_judge_discard(
        self,
        task_id: int,
        *,
        discard_type: str,
        model: str,
        raw_output: str,
        rule_set: str | None = None,
        rule_version: str | None = None,
    ) -> None: ...
    def complete_search(self, task_id: int) -> None: ...
    def complete_search_duplicate(self, task_id: int, *, result: dict[str, Any]) -> None: ...
    def complete_search_ready(
        self, task_id: int, *, candidate_id: int, result: dict[str, Any], ready_to_format: bool = False
    ) -> None: ...
    def list_odaily_reference_documents(self, *, since: datetime) -> list[SearchDocument]: ...
    def list_active_candidate_documents(self) -> list[SearchDocument]: ...
    def create_candidate_for_task(self, task: TaskRecord, *, search_result: dict[str, Any]) -> tuple[int, bool]: ...
    def link_task_to_candidate(self, task: TaskRecord, *, candidate_id: int, search_result: dict[str, Any]) -> None: ...
    def start_stage_attempt(self, task_id: int, *, stage: str, executor: str, input_evidence: dict[str, Any], rule_evidence: dict[str, Any]) -> int: ...
    def record_stage_attempt_response(self, attempt_id: int, raw_output: str) -> None: ...
    def record_stage_attempt_context(self, attempt_id: int, *, input_evidence: dict[str, Any], rule_evidence: dict[str, Any]) -> None: ...
    def complete_stage_attempt(self, attempt_id: int, *, result: dict[str, Any] | None = None) -> None: ...
    def fail_stage_attempt(self, attempt_id: int, error: str, *, error_code: str | None = None) -> None: ...
    def complete_write(
        self,
        task_id: int,
        *,
        prompt: PromptTemplateVersion,
        model: str,
        draft_title: str,
        draft_content: str,
        raw_output: str,
        trace: dict[str, Any],
        attempt_id: int | None = None,
    ) -> None: ...
    def complete_format_publish(
        self,
        task_id: int,
        *,
        final_title: str,
        final_content: str,
        attempt_id: int | None = None,
    ) -> None: ...
    def get_publisher_settings(self) -> PublisherSettingsRecord: ...
    def list_publisher_channels(self) -> list[PublisherChannelRecord]: ...
    def get_publisher_rule_config_snapshot(self) -> dict[str, Any] | None: ...
    def upsert_publisher_rule_config_snapshot(
        self,
        *,
        config_json: dict[str, Any],
        prompt_text: str,
        updated_by: str | None,
    ) -> None: ...
    def complete_publish(
        self,
        task_id: int,
        *,
        publisher_channel: str | None,
        publisher_model: str | None,
        publisher_category: str | None,
        publisher_decision: str,
        publisher_reason_code: str,
        publisher_output: dict[str, Any],
        push_result: dict[str, Any],
        telegram_result: dict[str, Any],
        decided_at: datetime,
        status: str,
        last_error: str | None = None,
    ) -> None: ...
    def fail_task(self, task_id: int, *, stage: ProcessingStage, error: str, status: str | None = None, error_code: str | None = None) -> None: ...
    def record_worker_heartbeat(
        self,
        *,
        component: str,
        worker_id: str,
        status: str,
        success: bool,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None: ...


def utc_now() -> datetime:
    return datetime.now(UTC)


def get_database_url() -> str:
    from packages.common.storage import load_postgres_settings

    return load_postgres_settings().dsn


def _import_psycopg():
    try:
        from psycopg.types.json import Jsonb
    except Exception as exc:  # pragma: no cover - exercised only when dependency is absent.
        raise RuntimeError("psycopg is required for PostgreSQL storage") from exc
    return None, None, Jsonb


def get_postgres_connect_timeout_seconds() -> int:
    from packages.common.storage import load_postgres_settings

    return load_postgres_settings().connect_timeout_seconds


def _row_to_task(row: dict[str, Any]) -> TaskRecord:
    return TaskRecord(
        id=int(row["id"]),
        source=str(row["source"]),
        source_item_id=str(row["source_item_id"]),
        source_url=row.get("source_url"),
        title=row.get("title"),
        content=str(row["content"]),
        raw_payload=row.get("raw_payload") or {},
        metadata=row.get("metadata") or {},
        status=str(row["status"]),
        published_at=row.get("published_at"),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
        claim_token=row.get("lease_token"),
    )


def _row_to_pipeline(row: dict[str, Any]) -> PipelineRecord:
    news_type = row.get("news_type")
    if news_type not in NEWS_TYPES:
        news_type = None
    publisher_channel = row.get("publisher_channel")
    if publisher_channel not in PUBLISHER_CHANNEL_KEYS:
        publisher_channel = None
    publisher_category = row.get("publisher_category")
    if publisher_category not in PUBLISHER_CATEGORIES:
        publisher_category = None
    publisher_decision = row.get("publisher_decision")
    if publisher_decision not in PUBLISHER_DECISIONS:
        publisher_decision = None
    writer_feature_mode_enabled = row.get("writer_feature_mode_enabled")
    return PipelineRecord(
        task_id=int(row["task_id"]),
        news_type=news_type,
        candidate_id=row.get("candidate_id"),
        judge_output=row.get("judge_output") or {},
        judge_completed_at=row.get("judge_completed_at"),
        search_result=row.get("search_result") or {},
        search_completed_at=row.get("search_completed_at"),
        prompt_template_key=row.get("prompt_template_key"),
        prompt_version_id=row.get("prompt_version_id"),
        writer_feature_mode_enabled=(
            bool(writer_feature_mode_enabled) if writer_feature_mode_enabled is not None else None
        ),
        writer_model=row.get("writer_model"),
        writer_output=row.get("writer_output") or {},
        draft_title=row.get("draft_title"),
        draft_content=row.get("draft_content"),
        write_completed_at=row.get("write_completed_at"),
        final_title=row.get("final_title"),
        final_content=row.get("final_content"),
        format_completed_at=row.get("format_completed_at"),
        publisher_channel=publisher_channel,
        publisher_model=row.get("publisher_model"),
        publisher_category=publisher_category,
        publisher_decision=publisher_decision,
        publisher_reason_code=row.get("publisher_reason_code"),
        publisher_output=row.get("publisher_output") or {},
        publisher_decided_at=row.get("publisher_decided_at"),
        publish_completed_at=row.get("publish_completed_at"),
        push_result=row.get("push_result") or {},
        telegram_result=row.get("telegram_result") or {},
        last_error=row.get("last_error"),
    )


def _row_to_prompt(row: dict[str, Any]) -> PromptTemplateVersion:
    return PromptTemplateVersion(
        id=int(row["id"]),
        template_key=str(row["template_key"]),
        version_number=int(row["version_number"]),
        content=str(row["content"]),
        feature_mode_enabled=bool(row.get("feature_mode_enabled") or False),
        feature_mode_text=str(row.get("feature_mode_text") or ""),
        note=row.get("note"),
        created_at=row.get("created_at"),
        published_at=row.get("published_at"),
    )


def _row_to_publisher_settings(row: dict[str, Any]) -> PublisherSettingsRecord:
    return PublisherSettingsRecord(
        enabled=bool(row.get("enabled", True)),
        timezone=str(row.get("timezone") or "Asia/Shanghai"),
        window_start_local=str(row.get("window_start_local") or "00:01:00"),
        window_end_local=str(row.get("window_end_local") or "07:30:00"),
        updated_at=row.get("updated_at"),
    )


def _row_to_publisher_channel(row: dict[str, Any]) -> PublisherChannelRecord:
    return PublisherChannelRecord(
        channel_key=str(row["channel_key"]),
        display_name=str(row["display_name"]),
        enabled=bool(row.get("enabled", False)),
        updated_at=row.get("updated_at"),
    )


class PostgresXProcessingRepository:
    def __init__(self, database_url: str | None = None) -> None:
        if database_url is not None:
            raise ValueError("Configure ODAILY_POSTGRES_DSN instead of passing a database URL")
        _psycopg, _dict_row, self._Jsonb = _import_psycopg()
        self.application_name = "odaily-x-processing"
        self._claim_context: ContextVar[tuple[int, str] | None] = ContextVar("x_processing_claim", default=None)

    def set_claim_context(self, task: TaskRecord) -> None:
        self._claim_context.set((task.id, task.claim_token or ""))

    @contextmanager
    def _connect(self, *, autocommit: bool = False):
        with connect_postgres(schema="main", application_name=self.application_name) as conn:
            if autocommit:
                yield conn
            else:
                with postgres_transaction(conn):
                    yield conn

    def init_schema(self) -> None:
        self.initialize_schema()
        from packages.common.source_exclusions import PostgresSourceExclusionRepository
        PostgresSourceExclusionRepository().init_schema()
        with connect_postgres(schema="main", application_name="odaily-x-processing-defaults") as conn:
            with postgres_transaction(conn):
                self._ensure_publisher_defaults(conn)

    @staticmethod
    def initialize_schema() -> None:
        with connect_postgres(schema="main", application_name="odaily-x-processing-migrate") as conn:
            apply_schema_migrations(
                conn,
                schema="main",
                component="x_processing",
                migrations=(PostgresMigration(
                    1, "x_processing_initial", sha256(SCHEMA_SQL.encode()).hexdigest(),
                    lambda connection: connection.execute(SCHEMA_SQL),
                ), PostgresMigration(
                    2, "x_processing_task_source_state_outbox", TASK_SOURCE_STATE_CHECKSUM,
                    _install_task_source_state_trigger,
                ), PostgresMigration(
                    3, "x_processing_task_lease_token", sha256(b"ALTER TABLE tasks ADD COLUMN IF NOT EXISTS lease_token text").hexdigest(),
                    lambda connection: connection.execute("ALTER TABLE tasks ADD COLUMN IF NOT EXISTS lease_token text"),
                ), PostgresMigration(
                    4, "x_processing_attempt_lease_token", sha256(b"ALTER TABLE x_processing_attempts ADD COLUMN IF NOT EXISTS lease_token text").hexdigest(),
                    lambda connection: connection.execute("ALTER TABLE x_processing_attempts ADD COLUMN IF NOT EXISTS lease_token text"),
                ), PostgresMigration(
                    5, "x_processing_external_error_counter", sha256(b"ALTER TABLE x_processing_attempts ADD COLUMN IF NOT EXISTS odaily_external_error_counted integer NOT NULL DEFAULT 0").hexdigest(),
                    lambda connection: connection.execute("ALTER TABLE x_processing_attempts ADD COLUMN IF NOT EXISTS odaily_external_error_counted integer NOT NULL DEFAULT 0"),
                )),
            )
    def _ensure_publisher_defaults(self, conn) -> None:
        conn.execute(
            """
            INSERT INTO publisher_settings (
                singleton_key,
                enabled,
                timezone,
                window_start_local,
                window_end_local
            )
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (singleton_key) DO NOTHING
            """,
            (
                PUBLISHER_SETTINGS_DEFAULT["singleton_key"],
                PUBLISHER_SETTINGS_DEFAULT["enabled"],
                PUBLISHER_SETTINGS_DEFAULT["timezone"],
                PUBLISHER_SETTINGS_DEFAULT["window_start_local"],
                PUBLISHER_SETTINGS_DEFAULT["window_end_local"],
            ),
        )
        for channel_key, display_name, enabled in PUBLISHER_CHANNEL_DEFAULTS:
            conn.execute(
                """
                INSERT INTO publisher_channels (channel_key, display_name, enabled)
                VALUES (%s, %s, %s)
                ON CONFLICT (channel_key) DO UPDATE
                SET display_name = EXCLUDED.display_name,
                    updated_at = now()
                """,
                (channel_key, display_name, enabled),
            )

    def clear_old_pending_x_tasks(self) -> int:
        with self._connect() as conn:
            row = conn.execute("DELETE FROM tasks WHERE source = 'x' AND status = 'pending' RETURNING id").fetchall()
            return len(row)

    def seed_prompt_templates(self, *, root_dir: Path) -> None:
        with self._connect() as conn:
            for template_key, (display_name, relative_path, note) in PROMPT_SEEDS.items():
                content = (root_dir / relative_path).read_text(encoding="utf-8")
                feature_mode_enabled = PROMPT_FEATURE_MODE_DEFAULTS.get(template_key, False)
                conn.execute(
                    """
                    INSERT INTO prompt_templates (template_key, display_name, feature_mode_enabled, feature_mode_text)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (template_key) DO UPDATE
                    SET display_name = EXCLUDED.display_name,
                        feature_mode_text = COALESCE(NULLIF(prompt_templates.feature_mode_text, ''), EXCLUDED.feature_mode_text),
                        updated_at = now()
                    """,
                    (template_key, display_name, feature_mode_enabled, _default_feature_mode_text(template_key)),
                )
                existing = conn.execute(
                    "SELECT active_version_id FROM prompt_templates WHERE template_key = %s",
                    (template_key,),
                ).fetchone()
                if existing and existing.get("active_version_id"):
                    continue
                version = conn.execute(
                    """
                    INSERT INTO prompt_template_versions (template_key, version_number, content, note, published_at)
                    VALUES (%s, 1, %s, %s, now())
                    ON CONFLICT (template_key, version_number) DO UPDATE
                    SET content = EXCLUDED.content,
                        note = EXCLUDED.note,
                        published_at = COALESCE(prompt_template_versions.published_at, now())
                    RETURNING id
                    """,
                    (template_key, content, note),
                ).fetchone()
                conn.execute(
                    """
                    UPDATE prompt_templates
                    SET active_version_id = %s,
                        updated_at = now()
                    WHERE template_key = %s
                    """,
                    (version["id"], template_key),
                )

    def claim_task(self, stage: ProcessingStage, *, worker_id: str, lock_seconds: int = 300) -> TaskRecord | None:
        return self._claim_task(stage, worker_id=worker_id, lock_seconds=lock_seconds)

    def claim_task_by_id(
        self,
        stage: ProcessingStage,
        *,
        task_id: int,
        worker_id: str,
        lock_seconds: int = 300,
    ) -> TaskRecord | None:
        return self._claim_task(stage, worker_id=worker_id, lock_seconds=lock_seconds, task_id=task_id)

    def _claim_task(
        self,
        stage: ProcessingStage,
        *,
        worker_id: str,
        lock_seconds: int = 300,
        task_id: int | None = None,
    ) -> TaskRecord | None:
        spec = STAGE_SPECS[stage]
        sources = tuple(WRITE_STAGE_SOURCES if stage in {"write", "format_publish", "publish"} else PROCESSING_SOURCES)
        source_filter = "t.source = ANY(%(sources)s)"
        if stage in {"judge", "judge_crypto"}:
            source_filter = """
                (
                    (t.source IN ('x', 'binance_square', 'telegram_channel') AND NOT COALESCE(xa.is_ai_source, false) AND t.status IN (%(claim_status)s, %(processing_status)s, %(failure_status)s))
                    OR (t.source = ANY(%(crypto_search_first_sources)s) AND t.status IN ('searched', %(processing_status)s, %(failure_status)s))
                    OR (
                        (
                            (t.source IN ('x', 'binance_square', 'telegram_channel') AND NOT COALESCE(xa.is_ai_source, false))
                            OR t.source = ANY(%(crypto_search_first_sources)s)
                        )
                        AND t.status IN (%(processing_status)s, %(failure_status)s)
                    )
                )
            """
            if stage == "judge":
                source_filter = """
                    (
                        (t.source IN ('x', 'binance_square', 'telegram_channel') AND t.status IN (%(claim_status)s, %(processing_status)s, %(failure_status)s))
                        OR (t.source = ANY(%(search_first_sources)s) AND t.status IN ('searched', %(processing_status)s, %(failure_status)s))
                        OR (t.source = ANY(%(sources)s) AND t.status IN (%(processing_status)s, %(failure_status)s))
                    )
                """
        elif stage == "judge_ai":
            source_filter = """
                (
                    (t.source = 'x' AND COALESCE(xa.is_ai_source, false) AND t.status IN (%(claim_status)s, %(processing_status)s, %(failure_status)s))
                    OR (t.source = %(ai_source)s AND t.status IN ('searched', %(processing_status)s, %(failure_status)s))
                    OR (
                        (
                            (t.source = 'x' AND COALESCE(xa.is_ai_source, false))
                            OR t.source = %(ai_source)s
                        )
                        AND t.status IN (%(processing_status)s, %(failure_status)s)
                    )
                )
            """
        elif stage == "judge_jin10":
            source_filter = """
                (
                    (t.source = %(jin10_source)s AND t.status IN (%(claim_status)s, %(processing_status)s, %(failure_status)s))
                )
            """
        elif stage == "search":
            source_filter = """
                (
                    (t.source IN ('x', 'telegram_channel') AND t.status IN (%(claim_status)s, %(processing_status)s, %(failure_status)s))
                    OR (t.source = %(jin10_source)s AND t.status IN (%(claim_status)s, %(processing_status)s, %(failure_status)s))
                    OR (t.source = ANY(%(search_first_sources)s) AND t.status IN ('pending', %(processing_status)s, %(failure_status)s))
                    OR (t.source = %(event_tracking_source)s AND t.status IN (%(claim_status)s, %(processing_status)s, %(failure_status)s))
                    OR (t.source = %(hyperliquid_source)s AND t.status IN (%(claim_status)s, %(processing_status)s, %(failure_status)s))
                    OR (t.source = ANY(%(sources)s) AND t.status IN (%(processing_status)s, %(failure_status)s))
                )
            """
        else:
            source_filter = "t.source = ANY(%(sources)s) AND t.status IN (%(claim_status)s, %(processing_status)s, %(failure_status)s)"
        with self._connect() as conn:
            row = conn.execute(
                f"""
                WITH candidate AS (
                    SELECT t.id
                    FROM tasks t
                    LEFT JOIN x_capture_accounts xa
                      ON t.source = 'x'
                     AND xa.username_lower = lower(COALESCE(t.metadata ->> 'account_username', t.metadata ->> 'author_username', ''))
                    WHERE {source_filter}
                      AND (%(task_id)s::bigint IS NULL OR t.id = %(task_id)s::bigint)
                      AND (t.locked_until IS NULL OR t.locked_until < now())
                    ORDER BY t.created_at ASC, t.id ASC
                    FOR UPDATE OF t SKIP LOCKED
                    LIMIT 1
                )
                UPDATE tasks t
                SET status = %(processing_status)s,
                    locked_by = %(worker_id)s,
                    locked_until = now() + (%(lock_seconds)s || ' seconds')::interval,
                    attempt_count = attempt_count + 1,
                    lease_token = gen_random_uuid()::text,
                    updated_at = now()
                FROM candidate
                WHERE t.id = candidate.id
                RETURNING t.*
                """,
                {
                    "claim_status": spec.claim_status,
                    "processing_status": spec.processing_status,
                    "failure_status": spec.failure_status,
                    "task_id": task_id,
                    "worker_id": worker_id,
                    "lock_seconds": lock_seconds,
                    "sources": list(sources),
                    "search_first_sources": list(SEARCH_FIRST_SOURCES),
                    "crypto_search_first_sources": list(CRYPTO_SEARCH_FIRST_SOURCES),
                    "ai_source": AI_SOURCE,
                    "event_tracking_source": EVENT_TRACKING_SOURCE,
                    "hyperliquid_source": HYPERLIQUID_SOURCE,
                    "jin10_source": JIN10_SOURCE,
                },
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "INSERT INTO x_task_pipeline (task_id) VALUES (%s) ON CONFLICT (task_id) DO NOTHING",
                (row["id"],),
            )
            task = _row_to_task(row)
            self.set_claim_context(task)
            return task

    def owns_claim(self, task_id: int) -> bool:
        return False

    def owns_task_claim(self, task: TaskRecord) -> bool:
        token = task.claim_token
        if not token:
            return False
        with self._connect(autocommit=True) as conn:
            row = conn.execute("SELECT 1 FROM tasks WHERE id=%s AND lease_token=%s AND locked_until>now()", (task.id, token)).fetchone()
        return bool(row)

    def _require_claim(self, conn, task_id: int) -> str:
        row = conn.execute("SELECT lease_token,locked_until FROM tasks WHERE id=%s FOR UPDATE", (task_id,)).fetchone()
        claim = self._claim_context.get()
        token = claim[1] if claim and claim[0] == int(task_id) else None
        if not token:
            raise RuntimeError("Missing PostgreSQL task claim token")
        if not row or row["lease_token"] != token or not row["locked_until"] or row["locked_until"] <= utc_now():
            raise RuntimeError("PostgreSQL task claim is stale")
        return token

    def _require_task_claim(self, conn, task: TaskRecord) -> str:
        """Validate the exact lease carried by a worker's task snapshot."""
        row = conn.execute(
            "SELECT lease_token,locked_until FROM tasks WHERE id=%s FOR UPDATE",
            (task.id,),
        ).fetchone()
        token = task.claim_token
        if not token or not row or row["lease_token"] != token:
            raise RuntimeError("PostgreSQL task claim is stale")
        if not row["locked_until"] or row["locked_until"] <= utc_now():
            raise RuntimeError("PostgreSQL task claim is stale")
        return token

    def _require_attempt_claim(self, conn, attempt_id: int):
        row = conn.execute(
            "SELECT task_id,lease_token,status,executor FROM x_processing_attempts WHERE id=%s",
            (attempt_id,),
        ).fetchone()
        if row is None:
            return None
        try:
            token = self._require_claim(conn, int(row["task_id"]))
        except RuntimeError:
            return None
        if row["status"] != "running" or row["lease_token"] != token:
            return None
        locked = conn.execute(
            "SELECT task_id,lease_token,status,executor FROM x_processing_attempts WHERE id=%s FOR UPDATE",
            (attempt_id,),
        ).fetchone()
        if locked is None or locked["status"] != "running" or locked["lease_token"] != token:
            return None
        return locked

    def is_event_tracking_cancelled(self, task_id: int) -> bool:
        with self._connect(autocommit=True) as conn:
            row = conn.execute(
                "SELECT source,status,metadata->'event_tracking'->>'dismissed_at' AS dismissed_at FROM tasks WHERE id = %s",
                (task_id,),
            ).fetchone()
        return bool(
            row
            and row["source"] == EVENT_TRACKING_SOURCE
            and (row["status"] == "event_tracking_cancelled" or row["dismissed_at"])
        )

    def get_pipeline(self, task_id: int) -> PipelineRecord:
        with self._connect(autocommit=True) as conn:
            row = conn.execute("SELECT * FROM x_task_pipeline WHERE task_id = %s", (task_id,)).fetchone()
        if row is None:
            raise ValueError(f"pipeline row not found for task {task_id}")
        return _row_to_pipeline(row)

    def get_task(self, task_id: int) -> TaskRecord:
        with self._connect(autocommit=True) as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = %s", (task_id,)).fetchone()
        if row is None:
            raise ValueError(f"task not found: {task_id}")
        return _row_to_task(row)

    def ensure_pipeline(self, task_id: int) -> None:
        with self._connect() as conn:
            conn.execute("INSERT INTO x_task_pipeline (task_id) VALUES (%s) ON CONFLICT (task_id) DO NOTHING", (task_id,))

    def count_legacy_unfinished_tasks(self) -> int:
        with self._connect(autocommit=True) as conn:
            row = conn.execute(
                """
                SELECT count(*)::int AS count
                FROM tasks
                WHERE source = ANY(%s)
                  AND status = ANY(%s)
                """,
                (LEGACY_SKIP_SOURCES, LEGACY_SKIP_UNFINISHED_STATUSES),
            ).fetchone()
        return int(row["count"]) if row else 0

    def mark_legacy_unfinished_tasks_skipped(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                """
                UPDATE tasks
                SET status = 'legacy_skipped',
                    locked_by = NULL,
                    locked_until = NULL,
                    updated_at = now()
                WHERE source = ANY(%s)
                  AND status = ANY(%s)
                RETURNING id
                """,
                (LEGACY_SKIP_SOURCES, LEGACY_SKIP_UNFINISHED_STATUSES),
            ).fetchall()
        return len(row)

    def get_active_prompt(self, template_key: str) -> PromptTemplateVersion:
        with self._connect(autocommit=True) as conn:
            row = conn.execute(
                """
                SELECT v.*, t.feature_mode_enabled, t.feature_mode_text
                FROM prompt_templates t
                JOIN prompt_template_versions v ON v.id = t.active_version_id
                WHERE t.template_key = %s
                  AND v.deleted_at IS NULL
                """,
                (template_key,),
            ).fetchone()
        if row is None:
            raise ValueError(f"active prompt not found: {template_key}")
        return _row_to_prompt(row)

    def append_prompt_version(
        self, *, template_key: str, appendix: str, note: str,
    ) -> tuple[PromptTemplateVersion, bool]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT v.*, t.feature_mode_enabled, t.feature_mode_text "
                "FROM prompt_templates t JOIN prompt_template_versions v ON v.id=t.active_version_id "
                "WHERE t.template_key=%s AND v.deleted_at IS NULL FOR UPDATE OF t",
                (template_key,),
            ).fetchone()
            if row is None:
                raise ValueError(f"active prompt not found: {template_key}")
            active = _row_to_prompt(row)
            addition = appendix.strip()
            content = active.content if not addition or addition in active.content else (
                active.content + ("\n\n" if active.content and not active.content.endswith("\n") else "\n" if active.content else "") + addition
            )
            if content == active.content:
                return active, False
            version_number = int(conn.execute(
                "SELECT COALESCE(MAX(version_number),0)+1 AS version_number "
                "FROM prompt_template_versions WHERE template_key=%s",
                (template_key,),
            ).fetchone()["version_number"])
            timestamp = utc_now()
            version = conn.execute(
                "INSERT INTO prompt_template_versions(template_key,version_number,content,note,created_at,published_at) "
                "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                (template_key, version_number, content, note, timestamp, timestamp),
            ).fetchone()
            conn.execute(
                "UPDATE prompt_templates SET active_version_id=%s,updated_at=%s WHERE template_key=%s",
                (version["id"], timestamp, template_key),
            )
            updated = conn.execute(
                "SELECT v.*,t.feature_mode_enabled,t.feature_mode_text FROM prompt_templates t "
                "JOIN prompt_template_versions v ON v.id=t.active_version_id "
                "WHERE t.template_key=%s AND v.deleted_at IS NULL",
                (template_key,),
            ).fetchone()
        if updated is None:
            raise ValueError(f"active prompt not found after update: {template_key}")
        return _row_to_prompt(updated), True

    def replace_prompt_version(
        self, *, template_key: str, expected_version_id: int, expected_content_sha256: str,
        content: str, note: str,
    ) -> PromptTemplateVersion:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT v.*,t.feature_mode_enabled,t.feature_mode_text FROM prompt_templates t "
                "JOIN prompt_template_versions v ON v.id=t.active_version_id "
                "WHERE t.template_key=%s AND v.deleted_at IS NULL FOR UPDATE OF t",
                (template_key,),
            ).fetchone()
            if row is None:
                raise ValueError(f"active prompt not found: {template_key}")
            active = _row_to_prompt(row)
            if active.id != expected_version_id or sha256(active.content.encode("utf-8")).hexdigest() != expected_content_sha256:
                raise RuntimeError("目标 Prompt 已变化，请重新生成提案")
            version_number = int(conn.execute(
                "SELECT COALESCE(MAX(version_number),0)+1 AS version_number "
                "FROM prompt_template_versions WHERE template_key=%s",
                (template_key,),
            ).fetchone()["version_number"])
            timestamp = utc_now()
            version = conn.execute(
                "INSERT INTO prompt_template_versions(template_key,version_number,content,note,created_at,published_at) "
                "VALUES(%s,%s,%s,%s,%s,%s) RETURNING id",
                (template_key, version_number, content, note, timestamp, timestamp),
            ).fetchone()
            updated = conn.execute(
                "UPDATE prompt_templates SET active_version_id=%s,updated_at=%s WHERE template_key=%s RETURNING template_key",
                (version["id"], timestamp, template_key),
            ).fetchone()
            result = conn.execute(
                "SELECT v.*,t.feature_mode_enabled,t.feature_mode_text FROM prompt_templates t "
                "JOIN prompt_template_versions v ON v.id=t.active_version_id WHERE t.template_key=%s",
                (template_key,),
            ).fetchone() if updated else None
        if result is None:
            raise ValueError(f"active prompt not found after replacement: {template_key}")
        return _row_to_prompt(result)

    def publish_prompt_policy(
        self, *, template_key: str, prompt_appendix: str, feature_mode_appendix: str, note: str,
    ) -> tuple[PromptTemplateVersion, bool, bool]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT v.*,t.feature_mode_enabled,t.feature_mode_text FROM prompt_templates t "
                "JOIN prompt_template_versions v ON v.id=t.active_version_id "
                "WHERE t.template_key=%s AND v.deleted_at IS NULL FOR UPDATE OF t",
                (template_key,),
            ).fetchone()
            if row is None:
                raise ValueError(f"active prompt not found: {template_key}")
            active = _row_to_prompt(row)
            content = _append_prompt_text(active.content, prompt_appendix)
            feature_text = _append_prompt_text(active.feature_mode_text, feature_mode_appendix)
            content_changed = content != active.content
            feature_changed = feature_text != active.feature_mode_text
            timestamp = utc_now()
            if content_changed:
                version_number = int(conn.execute(
                    "SELECT COALESCE(MAX(version_number),0)+1 AS version_number "
                    "FROM prompt_template_versions WHERE template_key=%s",
                    (template_key,),
                ).fetchone()["version_number"])
                version = conn.execute(
                    "INSERT INTO prompt_template_versions(template_key,version_number,content,note,created_at,published_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                    (template_key, version_number, content, note, timestamp, timestamp),
                ).fetchone()
                conn.execute(
                    "UPDATE prompt_templates SET active_version_id=%s,feature_mode_text=%s,updated_at=%s WHERE template_key=%s",
                    (version["id"], feature_text, timestamp, template_key),
                )
            elif feature_changed:
                conn.execute(
                    "UPDATE prompt_templates SET feature_mode_text=%s,updated_at=%s WHERE template_key=%s",
                    (feature_text, timestamp, template_key),
                )
            updated = conn.execute(
                "SELECT v.*,t.feature_mode_enabled,t.feature_mode_text FROM prompt_templates t "
                "JOIN prompt_template_versions v ON v.id=t.active_version_id "
                "WHERE t.template_key=%s AND v.deleted_at IS NULL",
                (template_key,),
            ).fetchone()
        if updated is None:
            raise ValueError(f"active prompt not found after policy update: {template_key}")
        return _row_to_prompt(updated), content_changed, feature_changed

    def get_publisher_settings(self) -> PublisherSettingsRecord:
        with self._connect() as conn:
            self._ensure_publisher_defaults(conn)
            row = conn.execute(
                """
                SELECT enabled, timezone, window_start_local, window_end_local, updated_at
                FROM publisher_settings
                WHERE singleton_key = 'global'
                """,
            ).fetchone()
        if row is None:
            raise ValueError("publisher settings not found")
        return _row_to_publisher_settings(row)

    def list_publisher_channels(self) -> list[PublisherChannelRecord]:
        with self._connect() as conn:
            self._ensure_publisher_defaults(conn)
            rows = conn.execute(
                """
                SELECT channel_key, display_name, enabled, updated_at
                FROM publisher_channels
                ORDER BY channel_key ASC
                """,
            ).fetchall()
        return [_row_to_publisher_channel(row) for row in rows]

    def get_publisher_rule_config_snapshot(self) -> dict[str, Any] | None:
        with self._connect(autocommit=True) as conn:
            exists = conn.execute(
                "SELECT to_regclass('main.publisher_rule_config') AS reg"
            ).fetchone()
            if exists is None or exists.get("reg") is None:
                return None
            row = conn.execute(
                """
                SELECT config_json
                FROM publisher_rule_config
                WHERE singleton_key = 'global'
                """,
            ).fetchone()
        if row is None:
            return None
        payload = row.get("config_json") or {}
        return payload if isinstance(payload, dict) else None

    def upsert_publisher_rule_config_snapshot(
        self,
        *,
        config_json: dict[str, Any],
        prompt_text: str,
        updated_by: str | None,
    ) -> None:
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT to_regclass('main.publisher_rule_config') AS reg"
            ).fetchone()
            if exists is None or exists.get("reg") is None:
                conn.rollback()
                return
            conn.execute(
                """
                INSERT INTO publisher_rule_config (
                    singleton_key,
                    config_json,
                    prompt_text,
                    updated_by,
                    updated_at
                )
                VALUES ('global', %(config_json)s, %(prompt_text)s, %(updated_by)s, now())
                ON CONFLICT (singleton_key) DO UPDATE
                SET config_json = EXCLUDED.config_json,
                    prompt_text = EXCLUDED.prompt_text,
                    updated_by = EXCLUDED.updated_by,
                    updated_at = EXCLUDED.updated_at
                """,
                {
                    "config_json": self._Jsonb(config_json),
                    "prompt_text": prompt_text,
                    "updated_by": updated_by,
                },
            )

    def complete_judge(
        self,
        task_id: int,
        *,
        news_type: NewsType,
        model: str,
        raw_output: str,
        rule_set: str | None = None,
        rule_version: str | None = None,
    ) -> None:
        output = {"route": news_type, "discard_type": "none", "raw_output": raw_output}
        if rule_set:
            output["rule_set"] = rule_set
        if rule_version:
            output["rule_version"] = rule_version
        with self._connect() as conn:
            self._require_claim(conn, task_id)
            conn.execute(
                """
                UPDATE x_task_pipeline
                SET news_type = %s,
                    judge_model = %s,
                    judge_output = %s,
                    judge_completed_at = now(),
                    last_error = NULL,
                    updated_at = now()
                WHERE task_id = %s
                """,
                (
                    news_type,
                    model,
                    self._Jsonb(output),
                    task_id,
                ),
            )
            task = conn.execute("SELECT source FROM tasks WHERE id = %s", (task_id,)).fetchone()
            next_status = "deduped" if task and task.get("source") in SEARCH_FIRST_SOURCES else "judged"
            self._set_task_status(conn, task_id, next_status)

    def complete_judge_discard(
        self,
        task_id: int,
        *,
        discard_type: str,
        model: str,
        raw_output: str,
        rule_set: str | None = None,
        rule_version: str | None = None,
    ) -> None:
        output = {"route": "discard", "discard_type": discard_type, "raw_output": raw_output}
        if rule_set:
            output["rule_set"] = rule_set
        if rule_version:
            output["rule_version"] = rule_version
        with self._connect() as conn:
            self._require_claim(conn, task_id)
            conn.execute(
                """
                UPDATE x_task_pipeline
                SET news_type = NULL,
                    judge_model = %s,
                    judge_output = %s,
                    judge_completed_at = now(),
                    last_error = NULL,
                    updated_at = now()
                WHERE task_id = %s
                """,
                (
                    model,
                    self._Jsonb(output),
                    task_id,
                ),
            )
            self._release_primary_candidate(conn, task_id=task_id, release_reason="discarded")
            self._set_task_status(conn, task_id, "discarded")

    def complete_search(self, task_id: int) -> None:
        self.complete_search_ready(task_id, candidate_id=0, result={"skipped": True, "reason": "searcher is no-op"})

    def complete_search_duplicate(self, task_id: int, *, result: dict[str, Any]) -> None:
        with self._connect() as conn:
            self._require_claim(conn, task_id)
            candidate_id = result.get("candidate_id")
            conn.execute(
                """
                UPDATE x_task_pipeline
                SET candidate_id = COALESCE(%s, candidate_id),
                    search_result = %s,
                    search_completed_at = now(),
                    last_error = NULL,
                    updated_at = now()
                WHERE task_id = %s
                """,
                (candidate_id, self._Jsonb(result), task_id),
            )
            self._set_task_status(conn, task_id, "duplicate")

    def complete_search_ready(
        self, task_id: int, *, candidate_id: int, result: dict[str, Any], ready_to_format: bool = False
    ) -> None:
        with self._connect() as conn:
            self._require_claim(conn, task_id)
            conn.execute(
                """
                UPDATE x_task_pipeline
                SET candidate_id = NULLIF(%s, 0),
                    search_result = %s,
                    search_completed_at = now(),
                    last_error = NULL,
                    updated_at = now()
                WHERE task_id = %s
                """,
                (candidate_id, self._Jsonb(result), task_id),
            )
            task = conn.execute("SELECT source FROM tasks WHERE id = %s", (task_id,)).fetchone()
            next_status = "searched" if task and task.get("source") in SEARCH_FIRST_SOURCES else "deduped"
            self._set_task_status(conn, task_id, "written" if ready_to_format else next_status)

    def list_odaily_reference_documents(self, *, since: datetime) -> list[SearchDocument]:
        with self._connect(autocommit=True) as conn:
            rows = conn.execute(
                """
                SELECT source_item_id, source_url, title, content, published_at, raw_payload, metadata
                FROM odaily_reference_items
                WHERE published_at IS NULL OR published_at >= %s
                ORDER BY published_at DESC NULLS LAST, updated_at DESC
                """,
                (since,),
            ).fetchall()
        return [
            SearchDocument(
                doc_type="odaily_reference",
                doc_id=str(row["source_item_id"]),
                title=row.get("title"),
                content=str(row["content"]),
                source=ODAILY_REFERENCE_SOURCE,
                source_url=row.get("source_url"),
                published_at=row.get("published_at"),
                metadata=row.get("metadata") or {},
            )
            for row in rows
        ]

    def list_active_candidate_documents(self) -> list[SearchDocument]:
        created_after = utc_now() - ACTIVE_CANDIDATE_TTL
        with self._connect(autocommit=True) as conn:
            rows = conn.execute(
                """
                SELECT id, primary_task_id, title, content, status, metadata, created_at, updated_at, expires_at
                FROM search_event_candidates
                WHERE status = 'active'
                  AND created_at > %s
                  AND expires_at > now()
                ORDER BY updated_at DESC
                """,
                (created_after,),
            ).fetchall()
        return [
            SearchDocument(
                doc_type="candidate",
                doc_id=str(row["id"]),
                title=row.get("title"),
                content=str(row["content"]),
                source="candidate",
                task_id=row.get("primary_task_id"),
                candidate_id=int(row["id"]),
                status=row.get("status"),
                created_at=row.get("created_at"),
                updated_at=row.get("updated_at"),
                expires_at=row.get("expires_at"),
                metadata=row.get("metadata") or {},
            )
            for row in rows
        ]

    def create_candidate_for_task(self, task: TaskRecord, *, search_result: dict[str, Any]) -> tuple[int, bool]:
        text = f"{task.title or ''}\n{task.content}".strip()
        digest = content_hash(text)
        expires_at = utc_now() + ACTIVE_CANDIDATE_TTL
        created_after = utc_now() - ACTIVE_CANDIDATE_TTL
        with self._connect() as conn:
            with conn.transaction():
                self._require_task_claim(conn, task)
                conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (digest,))
                existing = conn.execute(
                    """
                    SELECT id, primary_task_id
                    FROM search_event_candidates
                    WHERE content_hash = %s
                      AND status = 'active'
                      AND created_at > %s
                      AND expires_at > now()
                    ORDER BY created_at ASC
                    LIMIT 1
                    """,
                    (digest, created_after),
                ).fetchone()
                if existing is not None:
                    candidate_id = int(existing["id"])
                    if int(existing["primary_task_id"]) == task.id:
                        self._insert_event_source(conn, candidate_id=candidate_id, task=task, role="primary", search_result=search_result)
                        return candidate_id, True
                    self._insert_event_source(conn, candidate_id=candidate_id, task=task, role="supporting", search_result=search_result)
                    return candidate_id, False
                row = conn.execute(
                    """
                    INSERT INTO search_event_candidates (
                        primary_task_id, status, title, content, content_hash, metadata, expires_at
                    )
                    VALUES (%s, 'active', %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        task.id,
                        task.title,
                        task.content,
                        digest,
                        self._Jsonb({"source": task.source, "source_item_id": task.source_item_id}),
                        expires_at,
                    ),
                ).fetchone()
                candidate_id = int(row["id"])
                self._insert_event_source(conn, candidate_id=candidate_id, task=task, role="primary", search_result=search_result)
            return candidate_id, True

    def link_task_to_candidate(self, task: TaskRecord, *, candidate_id: int, search_result: dict[str, Any]) -> None:
        with self._connect() as conn:
            with conn.transaction():
                self._require_task_claim(conn, task)
                self._insert_event_source(conn, candidate_id=candidate_id, task=task, role="supporting", search_result=search_result)

    def _insert_event_source(self, conn, *, candidate_id: int, task: TaskRecord, role: str, search_result: dict[str, Any]) -> None:
        conn.execute(
            """
            INSERT INTO search_event_sources (
                candidate_id, task_id, source, source_item_id, source_url, title, content, role, metadata
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (candidate_id, task_id) DO UPDATE SET
                role = EXCLUDED.role,
                metadata = EXCLUDED.metadata,
                updated_at = now()
            """,
            (
                candidate_id,
                task.id,
                task.source,
                task.source_item_id,
                task.source_url,
                task.title,
                task.content,
                role,
                self._Jsonb({"search_result": search_result}),
            ),
        )

    def start_stage_attempt(
        self, task_id: int, *, stage: str, executor: str,
        input_evidence: dict[str, Any], rule_evidence: dict[str, Any],
    ) -> int:
        with self._connect() as conn:
            claim_token = self._require_claim(conn, task_id)
            next_no = conn.execute(
                "SELECT COALESCE(MAX(attempt_no),0)+1 AS attempt_no FROM x_processing_attempts WHERE task_id=%s AND stage=%s",
                (task_id, stage),
            ).fetchone()
            row = conn.execute(
                "INSERT INTO x_processing_attempts(task_id,stage,attempt_no,executor,status,started_at,input_json,rule_json,lease_token) "
                "VALUES (%s,%s,%s,%s,'running',now(),%s,%s,%s) RETURNING id,started_at",
                (task_id, stage, int(next_no["attempt_no"]), executor,
                 self._Jsonb(input_evidence), self._Jsonb(rule_evidence), claim_token),
            ).fetchone()
            self._append_attempt_event(conn, int(row["id"]), task_id, "started", "running", row["started_at"])
            return int(row["id"])

    def record_stage_attempt_response(self, attempt_id: int, raw_output: str) -> None:
        import gzip
        import hashlib

        payload = raw_output.encode("utf-8")
        compressed = gzip.compress(payload)
        with self._connect() as conn:
            row = self._require_attempt_claim(conn, attempt_id)
            if row is None:
                return
            call = conn.execute(
                "SELECT COALESCE(MAX(call_no),0)+1 AS call_no FROM x_processing_attempt_events "
                "WHERE attempt_id=%s AND event_type='response_received'",
                (attempt_id,),
            ).fetchone()
            digest = hashlib.sha256(payload).hexdigest()
            now = utc_now()
            conn.execute(
                "UPDATE x_processing_attempts SET response_gzip=%s,response_excerpt=%s,response_sha256=%s,"
                "response_bytes=%s,response_received_at=%s WHERE id=%s",
                (compressed, raw_output[:1000], digest, len(payload), now, attempt_id),
            )
            conn.execute(
                "INSERT INTO x_processing_attempt_events(attempt_id,task_id,event_type,status,happened_at,call_no,executor,"
                "response_gzip,response_sha256,response_bytes,response_excerpt) "
                "VALUES (%s,%s,'response_received','running',%s,%s,%s,%s,%s,%s,%s)",
                (attempt_id, int(row["task_id"]), now, int(call["call_no"]), row["executor"],
                 compressed, digest, len(payload), raw_output[:1000]),
            )

    def record_stage_attempt_context(
        self, attempt_id: int, *, input_evidence: dict[str, Any], rule_evidence: dict[str, Any],
    ) -> None:
        with self._connect() as conn:
            if self._require_attempt_claim(conn, attempt_id) is None:
                return
            conn.execute(
                "UPDATE x_processing_attempts SET input_json=%s,rule_json=%s WHERE id=%s",
                (self._Jsonb(input_evidence), self._Jsonb(rule_evidence), attempt_id),
            )

    def complete_stage_attempt(self, attempt_id: int, *, result: dict[str, Any] | None = None) -> None:
        with self._connect() as conn:
            self._finish_stage_attempt(conn, attempt_id, "succeeded", result=result)

    def fail_stage_attempt(self, attempt_id: int, error: str, *, error_code: str | None = None) -> None:
        with self._connect() as conn:
            self._finish_stage_attempt(conn, attempt_id, "failed", error=error, error_code=error_code)

    def _finish_stage_attempt(
        self, conn, attempt_id: int, outcome: str, *, error: str | None = None,
        error_code: str | None = None, result: dict[str, Any] | None = None,
        release_lease: bool = True,
    ) -> None:
        row = self._require_attempt_claim(conn, attempt_id)
        if row is None:
            return
        now = utc_now()
        conn.execute(
            "UPDATE x_processing_attempts SET status=%s,finished_at=%s,error_code=%s,error_message=%s,result_json=%s WHERE id=%s",
            (outcome, now, error_code, error[:2000] if error else None, self._Jsonb(result or {}), attempt_id),
        )
        self._append_attempt_event(conn, attempt_id, int(row["task_id"]), outcome, outcome, now,
                                  error_code=error_code, error=error)
        if release_lease:
            conn.execute(
                "UPDATE tasks SET locked_by=NULL,locked_until=NULL,updated_at=now() WHERE id=%s AND lease_token=%s",
                (int(row["task_id"]), row["lease_token"]),
            )

    @staticmethod
    def _append_attempt_event(
        conn, attempt_id: int, task_id: int, event_type: str, status: str, happened_at: datetime,
        *, error_code: str | None = None, error: str | None = None,
    ) -> None:
        conn.execute(
            "INSERT INTO x_processing_attempt_events(attempt_id,task_id,event_type,status,happened_at,error_code,error_message) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (attempt_id, task_id, event_type, status, happened_at, error_code, error[:2000] if error else None),
        )

    def complete_write(
        self,
        task_id: int,
        *,
        prompt: PromptTemplateVersion,
        model: str,
        draft_title: str,
        draft_content: str,
        raw_output: str,
        trace: dict[str, Any],
        attempt_id: int | None = None,
    ) -> None:
        with self._connect() as conn:
            self._require_claim(conn, task_id)
            conn.execute(
                """
                UPDATE x_task_pipeline
                SET prompt_template_key = %s,
                    prompt_version_id = %s,
                    writer_feature_mode_enabled = %s,
                    writer_model = %s,
                    writer_output = %s,
                    draft_title = %s,
                    draft_content = %s,
                    write_completed_at = now(),
                    last_error = NULL,
                    updated_at = now()
                WHERE task_id = %s
                """,
                (
                    prompt.template_key,
                    prompt.id,
                    prompt.feature_mode_enabled,
                    model,
                    self._Jsonb({"raw_output": raw_output, "trace": trace}),
                    draft_title,
                    draft_content,
                    task_id,
                ),
            )
            self._set_task_status(conn, task_id, "written")

    def complete_format_publish(
        self,
        task_id: int,
        *,
        final_title: str,
        final_content: str,
    ) -> None:
        with self._connect() as conn:
            self._require_claim(conn, task_id)
            conn.execute(
                """
                UPDATE x_task_pipeline
                SET final_title = %(final_title)s,
                    final_content = %(final_content)s,
                    format_completed_at = now(),
                    last_error = NULL,
                    updated_at = now()
                WHERE task_id = %(task_id)s
                """,
                {
                    "final_title": final_title,
                    "final_content": final_content,
                    "task_id": task_id,
                },
            )
            self._set_task_status(conn, task_id, "publisher_pending")

    def complete_publish(
        self,
        task_id: int,
        *,
        publisher_channel: str | None,
        publisher_model: str | None,
        publisher_category: str | None,
        publisher_decision: str,
        publisher_reason_code: str,
        publisher_output: dict[str, Any],
        push_result: dict[str, Any],
        telegram_result: dict[str, Any],
        decided_at: datetime,
        status: str,
        last_error: str | None = None,
        attempt_id: int | None = None,
    ) -> None:
        with self._connect() as conn:
            self._require_claim(conn, task_id)
            conn.execute(
                """
                UPDATE x_task_pipeline
                SET publisher_channel = %(publisher_channel)s,
                    publisher_model = %(publisher_model)s,
                    publisher_category = %(publisher_category)s,
                    publisher_decision = %(publisher_decision)s,
                    publisher_reason_code = %(publisher_reason_code)s,
                    publisher_output = %(publisher_output)s,
                    publisher_decided_at = %(publisher_decided_at)s,
                    publish_completed_at = now(),
                    push_result = %(push_result)s,
                    telegram_result = %(telegram_result)s,
                    last_error = %(last_error)s,
                    updated_at = now()
                WHERE task_id = %(task_id)s
                """,
                {
                    "publisher_channel": publisher_channel,
                    "publisher_model": publisher_model,
                    "publisher_category": publisher_category,
                    "publisher_decision": publisher_decision,
                    "publisher_reason_code": publisher_reason_code,
                    "publisher_output": self._Jsonb(publisher_output),
                    "publisher_decided_at": decided_at,
                    "push_result": self._Jsonb(push_result),
                    "telegram_result": self._Jsonb(telegram_result),
                    "last_error": last_error[:2000] if last_error else None,
                    "task_id": task_id,
                },
            )
            if status == "publisher_failed":
                self._release_primary_candidate(conn, task_id=task_id, release_reason=status)
            self._set_task_status(conn, task_id, status)

    def fail_task(
        self, task_id: int, *, stage: ProcessingStage, error: str,
        status: str | None = None, error_code: str | None = None,
    ) -> None:
        status = status or STAGE_SPECS[stage].failure_status
        with self._connect() as conn:
            self._require_claim(conn, task_id)
            conn.execute(
                """
                UPDATE x_task_pipeline
                SET last_error = %s,
                    updated_at = now()
                WHERE task_id = %s
                """,
                (error[:2000], task_id),
            )
            attempt = conn.execute(
                "SELECT id FROM x_processing_attempts WHERE task_id=%s AND stage=%s AND status='running' "
                "ORDER BY id DESC LIMIT 1 FOR UPDATE",
                (task_id, str(stage)),
            ).fetchone()
            outcome = "failed" if status == STAGE_SPECS[stage].failure_status else "stopped"
            if attempt is not None:
                self._finish_stage_attempt(
                    conn, int(attempt["id"]), outcome, error=error, error_code=error_code,
                    release_lease=False,
                )
            else:
                next_no = conn.execute(
                    "SELECT COALESCE(MAX(attempt_no),0)+1 AS attempt_no FROM x_processing_attempts "
                    "WHERE task_id=%s AND stage=%s",
                    (task_id, str(stage)),
                ).fetchone()
                row = conn.execute(
                    "INSERT INTO x_processing_attempts(task_id,stage,attempt_no,executor,status,started_at,finished_at,error_code,error_message) "
                    "VALUES (%s,%s,%s,'x_processing_worker',%s,now(),now(),%s,%s) RETURNING id,started_at",
                    (task_id, str(stage), int(next_no["attempt_no"]), outcome, error_code, error[:2000]),
                ).fetchone()
                self._append_attempt_event(conn, int(row["id"]), task_id, outcome, outcome, row["started_at"],
                                           error_code=error_code, error=error)
            self._release_primary_candidate(conn, task_id=task_id, release_reason=status)
            self._set_task_status(conn, task_id, status)

    def record_worker_heartbeat(
        self,
        *,
        component: str,
        worker_id: str,
        status: str,
        success: bool,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO pipeline_worker_heartbeats (
                    component, worker_id, status, last_seen_at, last_success_at, last_error, metadata
                )
                VALUES (%s, %s, %s, now(), CASE WHEN %s THEN now() ELSE NULL END, %s, %s)
                ON CONFLICT (component, worker_id) DO UPDATE SET
                    status = EXCLUDED.status,
                    last_seen_at = EXCLUDED.last_seen_at,
                    last_success_at = CASE
                        WHEN %s THEN EXCLUDED.last_success_at
                        ELSE pipeline_worker_heartbeats.last_success_at
                    END,
                    last_error = EXCLUDED.last_error,
                    metadata = EXCLUDED.metadata,
                    updated_at = now()
                """,
                (
                    component,
                    worker_id,
                    status,
                    success,
                    (error or "")[:2000] if error else None,
                    self._Jsonb(metadata or {}, dumps=lambda value: json.dumps(
                        value, ensure_ascii=False,
                        default=lambda item: item.isoformat() if isinstance(item, datetime) else str(item),
                    )),
                    success,
                ),
            )

    def _set_task_status(self, conn, task_id: int, status: str) -> None:
        token = self._require_claim(conn, task_id)
        conn.execute(
            """
            UPDATE tasks
            SET status = %s,
                locked_by = NULL,
                updated_at = now()
            WHERE id = %s AND lease_token = %s
            """,
            (status, task_id, token),
        )
        attempt = conn.execute(
            "SELECT id,stage FROM x_processing_attempts WHERE task_id=%s AND lease_token=%s AND status='running' ORDER BY id DESC LIMIT 1 FOR UPDATE",
            (task_id, token),
        ).fetchone()
        if attempt:
            now = utc_now()
            conn.execute("UPDATE x_processing_attempts SET status='succeeded',finished_at=%s,result_json=%s WHERE id=%s",
                         (now, self._Jsonb({"task_status": status}), int(attempt["id"])))
            self._append_attempt_event(conn, int(attempt["id"]), task_id, "succeeded", "succeeded", now)
        conn.execute("UPDATE tasks SET locked_by=NULL,locked_until=NULL,updated_at=now() WHERE id=%s AND lease_token=%s", (task_id, token))

    def _release_primary_candidate(self, conn, *, task_id: int, release_reason: str) -> None:
        row = conn.execute(
            """
            SELECT c.id
            FROM x_task_pipeline p
            JOIN search_event_candidates c ON c.id = p.candidate_id
            WHERE p.task_id = %s
              AND c.primary_task_id = %s
              AND c.status = 'active'
            """,
            (task_id, task_id),
        ).fetchone()
        if row is None:
            return
        conn.execute(
            """
            UPDATE search_event_candidates
            SET status = 'inactive',
                expires_at = now(),
                metadata = metadata || %s,
                updated_at = now()
            WHERE id = %s
            """,
            (
                self._Jsonb(
                    {
                        "released_by_task_id": task_id,
                        "released_by_task_status": release_reason,
                    }
                ),
                row["id"],
            ),
        )


def create_x_processing_repository(database_url: str | None = None) -> XProcessingRepository:
    if database_url is not None:
        raise ValueError("Configure ODAILY_POSTGRES_DSN instead of passing a database URL")
    if load_storage_settings().backend == "postgres":
        return PostgresXProcessingRepository()
    from .sqlite_repository import SQLiteXProcessingRepository
    return SQLiteXProcessingRepository(load_storage_settings().sqlite_path)


class InMemoryXProcessingRepository:
    def __init__(self) -> None:
        self.tasks: dict[int, TaskRecord] = {}
        self.pipelines: dict[int, PipelineRecord] = {}
        self.odaily_references: list[SearchDocument] = []
        self.candidates: dict[int, SearchDocument] = {}
        self.event_sources: list[dict[str, Any]] = []
        self.publisher_settings = PublisherSettingsRecord(
            enabled=bool(PUBLISHER_SETTINGS_DEFAULT["enabled"]),
            timezone=str(PUBLISHER_SETTINGS_DEFAULT["timezone"]),
            window_start_local=str(PUBLISHER_SETTINGS_DEFAULT["window_start_local"]),
            window_end_local=str(PUBLISHER_SETTINGS_DEFAULT["window_end_local"]),
        )
        self.publisher_channels: dict[str, PublisherChannelRecord] = {
            channel_key: PublisherChannelRecord(
                channel_key=channel_key,
                display_name=display_name,
                enabled=enabled,
            )
            for channel_key, display_name, enabled in PUBLISHER_CHANNEL_DEFAULTS
        }
        self._next_candidate_id = 1
        self.prompts: dict[str, PromptTemplateVersion] = {
            key: PromptTemplateVersion(
                id=index,
                template_key=key,
                version_number=1,
                content=f"prompt {key}",
                feature_mode_enabled=PROMPT_FEATURE_MODE_DEFAULTS.get(key, False),
                feature_mode_text=_default_feature_mode_text(key),
            )
            for index, key in enumerate({*PROMPT_KEY_BY_NEWS_TYPE.values(), *PROMPT_SEEDS.keys()}, start=1)
        }
        self._locks: set[int] = set()

    def add_task(self, task: TaskRecord) -> None:
        self.tasks[task.id] = task

    def claim_task(self, stage: ProcessingStage, *, worker_id: str, lock_seconds: int = 300) -> TaskRecord | None:
        return self._claim_task(stage, worker_id=worker_id, lock_seconds=lock_seconds)

    def claim_task_by_id(
        self,
        stage: ProcessingStage,
        *,
        task_id: int,
        worker_id: str,
        lock_seconds: int = 300,
    ) -> TaskRecord | None:
        return self._claim_task(stage, worker_id=worker_id, lock_seconds=lock_seconds, task_id=task_id)

    def _claim_task(
        self,
        stage: ProcessingStage,
        *,
        worker_id: str,
        lock_seconds: int = 300,
        task_id: int | None = None,
    ) -> TaskRecord | None:
        spec = STAGE_SPECS[stage]
        allowed_sources = WRITE_STAGE_SOURCES if stage in {"write", "format_publish", "publish"} else PROCESSING_SOURCES
        for task in sorted(self.tasks.values(), key=lambda item: item.id):
            if task_id is not None and task.id != task_id:
                continue
            if task.source not in allowed_sources:
                continue
            claim_status = spec.claim_status
            if stage == "search" and task.source in SEARCH_FIRST_SOURCES:
                claim_status = "pending"
            elif stage in {"judge", "judge_crypto", "judge_ai"} and task.source in SEARCH_FIRST_SOURCES:
                claim_status = "searched"
            if stage == "judge_crypto" and (task.source == AI_SOURCE or _task_has_x_ai_source_label(task)):
                continue
            if stage == "judge_ai" and not (task.source == AI_SOURCE or _task_has_x_ai_source_label(task)):
                continue
            if stage == "judge_jin10" and task.source != JIN10_SOURCE:
                continue
            if task.status not in {claim_status, spec.processing_status, spec.failure_status} or task.id in self._locks:
                continue
            self._locks.add(task.id)
            updated = TaskRecord(**{**asdict(task), "status": spec.processing_status, "updated_at": utc_now()})
            self.tasks[task.id] = updated
            self.pipelines.setdefault(task.id, PipelineRecord(task_id=task.id))
            return updated
        return None

    def is_event_tracking_cancelled(self, task_id: int) -> bool:
        task = self.tasks.get(task_id)
        if task is None or task.source != EVENT_TRACKING_SOURCE:
            return False
        event_metadata = task.metadata.get("event_tracking")
        return task.status == "event_tracking_cancelled" or bool(
            isinstance(event_metadata, dict) and event_metadata.get("dismissed_at")
        )

    def get_pipeline(self, task_id: int) -> PipelineRecord:
        return self.pipelines[task_id]

    def get_active_prompt(self, template_key: str) -> PromptTemplateVersion:
        return self.prompts[template_key]

    def append_prompt_version(
        self,
        *,
        template_key: str,
        appendix: str,
        note: str,
    ) -> tuple[PromptTemplateVersion, bool]:
        current = self.prompts[template_key]
        normalized_appendix = appendix.strip()
        if not normalized_appendix or normalized_appendix in current.content:
            updated_content = current.content
        else:
            separator = (
                "\n\n"
                if current.content and not current.content.endswith("\n")
                else "\n"
                if current.content
                else ""
            )
            updated_content = f"{current.content}{separator}{normalized_appendix}"
        if updated_content == current.content:
            return current, False
        migrated = PromptTemplateVersion(
            id=max(prompt.id for prompt in self.prompts.values()) + 1,
            template_key=current.template_key,
            version_number=current.version_number + 1,
            content=updated_content,
            feature_mode_enabled=current.feature_mode_enabled,
            feature_mode_text=current.feature_mode_text,
            note=note,
            created_at=utc_now(),
            published_at=utc_now(),
        )
        self.prompts[template_key] = migrated
        return migrated, True

    def replace_prompt_version(
        self, *, template_key: str, expected_version_id: int, expected_content_sha256: str,
        content: str, note: str,
    ) -> PromptTemplateVersion:
        current = self.prompts[template_key]
        if current.id != expected_version_id or sha256(current.content.encode("utf-8")).hexdigest() != expected_content_sha256:
            raise RuntimeError("目标 Prompt 已变化，请重新生成提案")
        updated = replace(
            current,
            id=max(prompt.id for prompt in self.prompts.values()) + 1,
            version_number=current.version_number + 1,
            content=content,
            note=note,
            created_at=utc_now(),
            published_at=utc_now(),
        )
        self.prompts[template_key] = updated
        return updated

    def publish_prompt_policy(
        self,
        *,
        template_key: str,
        prompt_appendix: str,
        feature_mode_appendix: str,
        note: str,
    ) -> tuple[PromptTemplateVersion, bool, bool]:
        current = self.prompts[template_key]
        updated_content = _append_prompt_text(current.content, prompt_appendix)
        updated_feature_text = _append_prompt_text(current.feature_mode_text, feature_mode_appendix)
        prompt_changed = updated_content != current.content
        feature_mode_changed = updated_feature_text != current.feature_mode_text
        if prompt_changed:
            current = replace(
                current,
                id=max(prompt.id for prompt in self.prompts.values()) + 1,
                version_number=current.version_number + 1,
                content=updated_content,
                feature_mode_text=updated_feature_text,
                note=note,
                created_at=utc_now(),
                published_at=utc_now(),
            )
        elif feature_mode_changed:
            current = replace(current, feature_mode_text=updated_feature_text)
        self.prompts[template_key] = current
        return current, prompt_changed, feature_mode_changed

    def get_publisher_settings(self) -> PublisherSettingsRecord:
        return self.publisher_settings

    def list_publisher_channels(self) -> list[PublisherChannelRecord]:
        return [self.publisher_channels[key] for key in sorted(self.publisher_channels)]

    def complete_judge(
        self,
        task_id: int,
        *,
        news_type: NewsType,
        model: str,
        raw_output: str,
        rule_set: str | None = None,
        rule_version: str | None = None,
    ) -> None:
        current = self.pipelines[task_id]
        judge_output = {"route": news_type, "discard_type": "none", "raw_output": raw_output}
        if rule_set:
            judge_output["rule_set"] = rule_set
        if rule_version:
            judge_output["rule_version"] = rule_version
        self.pipelines[task_id] = PipelineRecord(
            **{
                **asdict(current),
                "news_type": news_type,
                "judge_output": judge_output,
                "judge_completed_at": utc_now(),
                "last_error": None,
            }
        )
        task = self.tasks[task_id]
        self._set_status(task_id, "deduped" if task.source in SEARCH_FIRST_SOURCES else "judged")

    def complete_judge_discard(
        self,
        task_id: int,
        *,
        discard_type: str,
        model: str,
        raw_output: str,
        rule_set: str | None = None,
        rule_version: str | None = None,
    ) -> None:
        current = self.pipelines[task_id]
        judge_output = {"route": "discard", "discard_type": discard_type, "raw_output": raw_output}
        if rule_set:
            judge_output["rule_set"] = rule_set
        if rule_version:
            judge_output["rule_version"] = rule_version
        self.pipelines[task_id] = PipelineRecord(
            **{
                **asdict(current),
                "news_type": None,
                "judge_output": judge_output,
                "judge_completed_at": utc_now(),
                "last_error": None,
            }
        )
        self._release_primary_candidate(task_id)
        self._set_status(task_id, "discarded")

    def complete_search(self, task_id: int) -> None:
        self.complete_search_ready(task_id, candidate_id=0, result={"skipped": True, "reason": "searcher is no-op"})

    def complete_search_duplicate(self, task_id: int, *, result: dict[str, Any]) -> None:
        current = self.pipelines[task_id]
        self.pipelines[task_id] = PipelineRecord(
            **{**asdict(current), "search_result": result, "search_completed_at": utc_now(), "last_error": None}
        )
        self._set_status(task_id, "duplicate")

    def complete_search_ready(
        self, task_id: int, *, candidate_id: int, result: dict[str, Any], ready_to_format: bool = False
    ) -> None:
        current = self.pipelines[task_id]
        self.pipelines[task_id] = PipelineRecord(
            **{
                **asdict(current),
                "candidate_id": candidate_id or None,
                "search_result": result,
                "search_completed_at": utc_now(),
                "last_error": None,
            }
        )
        task = self.tasks[task_id]
        next_status = "searched" if task.source in SEARCH_FIRST_SOURCES else "deduped"
        self._set_status(task_id, "written" if ready_to_format else next_status)

    def list_odaily_reference_documents(self, *, since: datetime) -> list[SearchDocument]:
        return [
            item
            for item in self.odaily_references
            if item.published_at is None or item.published_at >= since
        ]

    def list_active_candidate_documents(self) -> list[SearchDocument]:
        now = datetime.now(UTC)
        created_after = now - ACTIVE_CANDIDATE_TTL
        return [
            document
            for document in self.candidates.values()
            if (
                document.status == "active"
                and document.created_at is not None
                and document.created_at > created_after
                and document.expires_at is not None
                and document.expires_at > now
            )
        ]

    def create_candidate_for_task(self, task: TaskRecord, *, search_result: dict[str, Any]) -> tuple[int, bool]:
        for candidate_id, document in self.candidates.items():
            if document.task_id == task.id:
                self.event_sources.append(
                    {"candidate_id": candidate_id, "task_id": task.id, "role": "primary", "search_result": search_result}
                )
                return candidate_id, True
        candidate_id = self._next_candidate_id
        self._next_candidate_id += 1
        now = datetime.now(UTC)
        document = SearchDocument(
            doc_type="candidate",
            doc_id=str(candidate_id),
            title=task.title,
            content=task.content,
            source="candidate",
            task_id=task.id,
            candidate_id=candidate_id,
            status="active",
            created_at=now,
            updated_at=now,
            expires_at=now + ACTIVE_CANDIDATE_TTL,
            metadata={"source": task.source, "source_item_id": task.source_item_id},
        )
        self.candidates[candidate_id] = document
        self.event_sources.append({"candidate_id": candidate_id, "task_id": task.id, "role": "primary", "search_result": search_result})
        return candidate_id, True

    def link_task_to_candidate(self, task: TaskRecord, *, candidate_id: int, search_result: dict[str, Any]) -> None:
        self.event_sources.append({"candidate_id": candidate_id, "task_id": task.id, "role": "supporting", "search_result": search_result})

    def complete_write(
        self,
        task_id: int,
        *,
        prompt: PromptTemplateVersion,
        model: str,
        draft_title: str,
        draft_content: str,
        raw_output: str,
        trace: dict[str, Any],
    ) -> None:
        current = self.pipelines[task_id]
        self.pipelines[task_id] = PipelineRecord(
            **{
                **asdict(current),
                "prompt_template_key": prompt.template_key,
                "prompt_version_id": prompt.id,
                "writer_feature_mode_enabled": prompt.feature_mode_enabled,
                "writer_model": model,
                "writer_output": {"raw_output": raw_output, "trace": trace},
                "draft_title": draft_title,
                "draft_content": draft_content,
                "write_completed_at": utc_now(),
                "last_error": None,
            }
        )
        self._set_status(task_id, "written")

    def complete_format_publish(
        self,
        task_id: int,
        *,
        final_title: str,
        final_content: str,
    ) -> None:
        current = self.pipelines[task_id]
        self.pipelines[task_id] = PipelineRecord(
            **{
                **asdict(current),
                "final_title": final_title,
                "final_content": final_content,
                "format_completed_at": utc_now(),
                "last_error": None,
            }
        )
        self._set_status(task_id, "publisher_pending")

    def complete_publish(
        self,
        task_id: int,
        *,
        publisher_channel: str | None,
        publisher_model: str | None,
        publisher_category: str | None,
        publisher_decision: str,
        publisher_reason_code: str,
        publisher_output: dict[str, Any],
        push_result: dict[str, Any],
        telegram_result: dict[str, Any],
        decided_at: datetime,
        status: str,
        last_error: str | None = None,
    ) -> None:
        current = self.pipelines[task_id]
        self.pipelines[task_id] = PipelineRecord(
            **{
                **asdict(current),
                "publisher_channel": publisher_channel,
                "publisher_model": publisher_model,
                "publisher_category": publisher_category,
                "publisher_decision": publisher_decision,
                "publisher_reason_code": publisher_reason_code,
                "publisher_output": publisher_output,
                "publisher_decided_at": decided_at,
                "publish_completed_at": utc_now(),
                "push_result": push_result,
                "telegram_result": telegram_result,
                "last_error": last_error,
            }
        )
        if status == "publisher_failed":
            self._release_primary_candidate(task_id)
        self._set_status(task_id, status)

    def fail_task(self, task_id: int, *, stage: ProcessingStage, error: str, status: str | None = None) -> None:
        current = self.pipelines.get(task_id, PipelineRecord(task_id=task_id))
        self.pipelines[task_id] = PipelineRecord(**{**asdict(current), "last_error": error})
        self._release_primary_candidate(task_id)
        self._set_status(task_id, status or STAGE_SPECS[stage].failure_status)

    def record_worker_heartbeat(
        self,
        *,
        component: str,
        worker_id: str,
        status: str,
        success: bool,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        return None

    def _set_status(self, task_id: int, status: str) -> None:
        task = self.tasks[task_id]
        self.tasks[task_id] = TaskRecord(**{**asdict(task), "status": status, "updated_at": utc_now()})
        self._locks.discard(task_id)

    def _release_primary_candidate(self, task_id: int) -> None:
        candidate_id = self.pipelines.get(task_id, PipelineRecord(task_id=task_id)).candidate_id
        if candidate_id is None:
            return
        candidate = self.candidates.get(candidate_id)
        if candidate is None or candidate.task_id != task_id:
            return
        self.candidates.pop(candidate_id, None)


SCHEMA_SQL = PIPELINE_MONITORING_SCHEMA_SQL + CONSOLE_AUTH_SCHEMA_SQL + COMPETITOR_FILTER_SCHEMA_SQL + NEWSFLASH_EVENT_SCHEMA_SQL + """
CREATE TABLE IF NOT EXISTS tasks (
    id bigserial PRIMARY KEY,
    source text NOT NULL,
    source_item_id text NOT NULL,
    source_url text,
    title text,
    content text NOT NULL,
    published_at timestamptz,
    raw_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    status text NOT NULL DEFAULT 'pending',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    locked_by text,
    locked_until timestamptz,
    attempt_count integer NOT NULL DEFAULT 0,
    UNIQUE(source, source_item_id)
);

CREATE TABLE IF NOT EXISTS x_capture_accounts (
    id bigserial PRIMARY KEY,
    username text NOT NULL,
    username_lower text NOT NULL UNIQUE,
    display_name text,
    write_name text,
    profile_url text,
    enabled boolean NOT NULL DEFAULT true,
    is_ai_source boolean NOT NULL DEFAULT false,
    monitor_group text NOT NULL DEFAULT 'high',
    interval_seconds integer,
    seeded_at timestamptz,
    last_polled_at timestamptz,
    last_success_at timestamptz,
    last_error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS locked_by text;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS locked_until timestamptz;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS attempt_count integer NOT NULL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS published_at timestamptz;

CREATE INDEX IF NOT EXISTS idx_tasks_x_status_lock
ON tasks(source, status, locked_until, created_at ASC);

CREATE TABLE IF NOT EXISTS odaily_reference_items (
    source_item_id text PRIMARY KEY,
    source_url text,
    title text,
    content text NOT NULL,
    raw_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    published_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS prompt_templates (
    template_key text PRIMARY KEY,
    display_name text NOT NULL,
    active_version_id bigint,
    feature_mode_enabled boolean NOT NULL DEFAULT false,
    feature_mode_text text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE prompt_templates ADD COLUMN IF NOT EXISTS feature_mode_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE prompt_templates ADD COLUMN IF NOT EXISTS feature_mode_text text NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS prompt_template_versions (
    id bigserial PRIMARY KEY,
    template_key text NOT NULL REFERENCES prompt_templates(template_key) ON DELETE CASCADE,
    version_number integer NOT NULL,
    content text NOT NULL,
    note text,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    deleted_at timestamptz,
    UNIQUE (template_key, version_number)
);

ALTER TABLE prompt_template_versions ADD COLUMN IF NOT EXISTS deleted_at timestamptz;

CREATE TABLE IF NOT EXISTS publisher_settings (
    singleton_key text PRIMARY KEY,
    enabled boolean NOT NULL DEFAULT true,
    timezone text NOT NULL DEFAULT 'Asia/Shanghai',
    window_start_local time NOT NULL DEFAULT '00:01',
    window_end_local time NOT NULL DEFAULT '07:30',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE publisher_settings ADD COLUMN IF NOT EXISTS enabled boolean NOT NULL DEFAULT true;
ALTER TABLE publisher_settings ADD COLUMN IF NOT EXISTS timezone text NOT NULL DEFAULT 'Asia/Shanghai';
ALTER TABLE publisher_settings ADD COLUMN IF NOT EXISTS window_start_local time NOT NULL DEFAULT '00:01';
ALTER TABLE publisher_settings ADD COLUMN IF NOT EXISTS window_end_local time NOT NULL DEFAULT '07:30';

CREATE TABLE IF NOT EXISTS publisher_channels (
    channel_key text PRIMARY KEY,
    display_name text NOT NULL,
    enabled boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE publisher_channels ADD COLUMN IF NOT EXISTS display_name text;
ALTER TABLE publisher_channels ADD COLUMN IF NOT EXISTS enabled boolean NOT NULL DEFAULT false;

CREATE TABLE IF NOT EXISTS publisher_rule_config (
    singleton_key text PRIMARY KEY,
    config_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    prompt_text text NOT NULL DEFAULT '',
    updated_by text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE publisher_rule_config ADD COLUMN IF NOT EXISTS config_json jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE publisher_rule_config ADD COLUMN IF NOT EXISTS prompt_text text NOT NULL DEFAULT '';
ALTER TABLE publisher_rule_config ADD COLUMN IF NOT EXISTS updated_by text;

CREATE TABLE IF NOT EXISTS x_task_pipeline (
    task_id bigint PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
    news_type text CHECK (news_type IS NULL OR news_type IN ('regular', 'onchain', 'funding', 'non_mainstream_media', 'ai_source', 'mainstream_media')),
    candidate_id bigint,
    judge_model text,
    judge_output jsonb NOT NULL DEFAULT '{}'::jsonb,
    judge_completed_at timestamptz,
    search_result jsonb NOT NULL DEFAULT '{}'::jsonb,
    search_completed_at timestamptz,
    prompt_template_key text REFERENCES prompt_templates(template_key),
    prompt_version_id bigint REFERENCES prompt_template_versions(id),
    writer_feature_mode_enabled boolean,
    writer_model text,
    writer_output jsonb NOT NULL DEFAULT '{}'::jsonb,
    draft_title text,
    draft_content text,
    write_completed_at timestamptz,
    final_title text,
    final_content text,
    format_completed_at timestamptz,
    publisher_channel text,
    publisher_model text,
    publisher_category text,
    publisher_decision text,
    publisher_reason_code text,
    publisher_output jsonb NOT NULL DEFAULT '{}'::jsonb,
    publisher_decided_at timestamptz,
    publish_completed_at timestamptz,
    push_result jsonb NOT NULL DEFAULT '{}'::jsonb,
    telegram_result jsonb NOT NULL DEFAULT '{}'::jsonb,
    last_error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE x_task_pipeline DROP CONSTRAINT IF EXISTS x_task_pipeline_news_type_check;
ALTER TABLE x_task_pipeline
    ADD CONSTRAINT x_task_pipeline_news_type_check
    CHECK (news_type IS NULL OR news_type IN ('regular', 'onchain', 'funding', 'non_mainstream_media', 'ai_source', 'mainstream_media'));

ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS candidate_id bigint;
ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS judge_completed_at timestamptz;
ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS search_completed_at timestamptz;
ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS writer_feature_mode_enabled boolean;
ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS write_completed_at timestamptz;
ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS format_completed_at timestamptz;
ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS publisher_channel text;
ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS publisher_model text;
ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS publisher_category text;
ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS publisher_decision text;
ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS publisher_reason_code text;
ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS publisher_output jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS publisher_decided_at timestamptz;
ALTER TABLE x_task_pipeline ADD COLUMN IF NOT EXISTS publish_completed_at timestamptz;

ALTER TABLE x_task_pipeline DROP CONSTRAINT IF EXISTS x_task_pipeline_publisher_channel_check;
ALTER TABLE x_task_pipeline
    ADD CONSTRAINT x_task_pipeline_publisher_channel_check
    CHECK (publisher_channel IS NULL OR publisher_channel IN ('external_media', 'x', 'competitor', 'jin10'));

ALTER TABLE x_task_pipeline DROP CONSTRAINT IF EXISTS x_task_pipeline_publisher_category_check;
ALTER TABLE x_task_pipeline
    ADD CONSTRAINT x_task_pipeline_publisher_category_check
    CHECK (
        publisher_category IS NULL
        OR publisher_category IN ('policy_regulation', 'people_view', 'major_project_progress', 'funding', 'other')
    );

ALTER TABLE x_task_pipeline DROP CONSTRAINT IF EXISTS x_task_pipeline_publisher_decision_check;
ALTER TABLE x_task_pipeline
    ADD CONSTRAINT x_task_pipeline_publisher_decision_check
    CHECK (publisher_decision IS NULL OR publisher_decision IN ('auto_publish', 'manual_review', 'failed'));

CREATE TABLE IF NOT EXISTS search_event_candidates (
    id bigserial PRIMARY KEY,
    primary_task_id bigint REFERENCES tasks(id) ON DELETE SET NULL,
    status text NOT NULL DEFAULT 'active',
    title text,
    content text NOT NULL,
    content_hash text NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS search_event_sources (
    id bigserial PRIMARY KEY,
    candidate_id bigint NOT NULL REFERENCES search_event_candidates(id) ON DELETE CASCADE,
    task_id bigint REFERENCES tasks(id) ON DELETE SET NULL,
    source text NOT NULL,
    source_item_id text NOT NULL,
    source_url text,
    title text,
    content text NOT NULL,
    role text NOT NULL CHECK (role IN ('primary', 'supporting')),
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (candidate_id, task_id)
);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'x_task_pipeline_candidate_fk'
    ) THEN
        ALTER TABLE x_task_pipeline
        ADD CONSTRAINT x_task_pipeline_candidate_fk
        FOREIGN KEY (candidate_id) REFERENCES search_event_candidates(id) ON DELETE SET NULL;
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS idx_x_task_pipeline_news_type ON x_task_pipeline(news_type);
CREATE INDEX IF NOT EXISTS idx_x_task_pipeline_candidate ON x_task_pipeline(candidate_id);
CREATE INDEX IF NOT EXISTS idx_odaily_reference_published ON odaily_reference_items(published_at DESC);
CREATE INDEX IF NOT EXISTS idx_search_candidates_status_expires ON search_event_candidates(status, expires_at);
CREATE INDEX IF NOT EXISTS idx_search_candidates_hash ON search_event_candidates(content_hash);
CREATE INDEX IF NOT EXISTS idx_search_sources_candidate ON search_event_sources(candidate_id);
CREATE INDEX IF NOT EXISTS idx_prompt_versions_template ON prompt_template_versions(template_key, version_number DESC);

DROP TRIGGER IF EXISTS trg_tasks_x_queue_notify ON tasks;
DROP FUNCTION IF EXISTS notify_x_task_queue_changed();

CREATE OR REPLACE FUNCTION notify_prompt_config_changed()
RETURNS trigger AS $$
BEGIN
    PERFORM pg_notify(
        'prompt_config_changed',
        json_build_object(
            'template_key',
            NEW.template_key,
            'active_version_id',
            NEW.active_version_id,
            'feature_mode_enabled',
            NEW.feature_mode_enabled,
            'feature_mode_text',
            NEW.feature_mode_text
        )::text
    );
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_prompt_templates_notify ON prompt_templates;
CREATE TRIGGER trg_prompt_templates_notify
AFTER UPDATE OF active_version_id, feature_mode_enabled, feature_mode_text ON prompt_templates
FOR EACH ROW
WHEN (
    OLD.active_version_id IS DISTINCT FROM NEW.active_version_id
    OR OLD.feature_mode_enabled IS DISTINCT FROM NEW.feature_mode_enabled
    OR OLD.feature_mode_text IS DISTINCT FROM NEW.feature_mode_text
)
EXECUTE FUNCTION notify_prompt_config_changed();

CREATE TABLE IF NOT EXISTS x_processing_attempts (
    id bigserial PRIMARY KEY,
    task_id bigint NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    stage text NOT NULL,
    attempt_no integer NOT NULL,
    executor text NOT NULL,
    lease_token text,
    status text NOT NULL,
    started_at timestamptz NOT NULL,
    response_received_at timestamptz,
    finished_at timestamptz,
    input_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    rule_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    response_gzip bytea,
    response_sha256 text,
    response_bytes bigint,
    response_ref text,
    response_excerpt text,
    response_archive_error text,
    result_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    error_code text,
    error_message text,
    UNIQUE(task_id, stage, attempt_no)
);
CREATE INDEX IF NOT EXISTS idx_x_processing_attempts_task
ON x_processing_attempts(task_id, stage, attempt_no);
CREATE INDEX IF NOT EXISTS idx_x_processing_attempts_response_ref
ON x_processing_attempts(response_ref) WHERE response_ref IS NOT NULL;

CREATE TABLE IF NOT EXISTS x_processing_attempt_events (
    id bigserial PRIMARY KEY,
    attempt_id bigint NOT NULL REFERENCES x_processing_attempts(id) ON DELETE CASCADE,
    task_id bigint NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    event_type text NOT NULL,
    status text NOT NULL,
    happened_at timestamptz NOT NULL,
    error_code text,
    error_message text,
    call_no integer,
    executor text,
    response_gzip bytea,
    response_sha256 text,
    response_bytes bigint,
    response_ref text,
    response_excerpt text,
    response_archive_error text
);
CREATE INDEX IF NOT EXISTS idx_x_processing_attempt_events_task
ON x_processing_attempt_events(task_id, id);
CREATE INDEX IF NOT EXISTS idx_x_processing_attempt_events_response_ref
ON x_processing_attempt_events(response_ref) WHERE response_ref IS NOT NULL;
"""
