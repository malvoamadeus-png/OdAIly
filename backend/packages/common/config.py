from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import AliasChoices, BaseModel, Field, HttpUrl, ValidationError, field_validator

from .freshness import DEFAULT_PROCESSING_FRESHNESS_WINDOW_SECONDS
from .paths import get_paths


DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_DEEPSEEK_FAST_MODEL = "odaily-deepseek-fast"
DEFAULT_GPT_WRITER_MODEL = "odaily-gpt-writer"
DEFAULT_DEEPSEEK_REVIEW_MODEL = "odaily-deepseek-review"
DEFAULT_GPT_AUDITOR_MODEL = "odaily-gpt-auditor"
DEFAULT_DEEPSEEK_AUDITOR_MODEL = "odaily-deepseek-auditor"
DEFAULT_EXTERNAL_MEDIA_ALERT_DOMAIN_JUDGE_MODEL = "gpt-6-luna"
DEFAULT_AI_REQUEST_TIMEOUT_SECONDS = 90.0


DEFAULT_WATCHLIST = [
    "NVDA",
    "GOOGL",
    "MSFT",
    "AMZN",
    "ANT",
    "AVGO",
    "TSM",
    "META",
    "MU",
    "AMD",
    "ASML",
    "ORCL",
    "ARM",
    "PLTR",
    "IBM",
    "KLAC",
    "DELL",
    "MRVL",
    "PANW",
    "ANET",
    "SAP",
    "CRWD",
    "ISRG",
    "NOW",
    "CDNS",
    "ACN",
    "ADBE",
    "SNPS",
    "SNOW",
    "NXPI",
    "TER",
    "ALAB",
    "CRWV",
    "ON",
    "ROK",
    "BIDU",
    "IRM",
    "WDAY",
    "TWLO",
    "SMCI",
    "SYM",
    "TEAM",
    "CGNX",
    "TTD",
    "AVAV",
    "TEM",
    "TTEK",
    "PATH",
    "EPAM",
    "SOUN",
    "AMBA",
    "SPX",
    "VIX",
    "IXIC",
    "DJI",
]


class RetrySettings(BaseModel):
    max_attempts: int = Field(default=3, ge=1, le=5)
    backoff_seconds: float = Field(default=1.0, ge=0.0, le=60.0)


class TelegramDiscoverySettings(BaseModel):
    api_id: int
    api_hash: str
    session_path: str
    channel: str = "https://t.me/PhoenixNewsEN"
    proxy: str = "auto"
    poll_interval_seconds: int = Field(default=30, ge=5, le=300)
    retry_delay_seconds: int = Field(default=120, ge=10, le=3600)
    retry_max_attempts: int = Field(default=3, ge=1, le=10)
    timeout_seconds: float = Field(default=20.0, gt=0.0, le=60.0)
    connection_retries: int = Field(default=3, ge=1, le=10)


def load_telegram_discovery_settings() -> TelegramDiscoverySettings:
    load_dotenv()
    payload = {
        "api_id": os.getenv("TELEGRAM_DISCOVERY_API_ID"),
        "api_hash": os.getenv("TELEGRAM_DISCOVERY_API_HASH"),
        "session_path": os.getenv("TELEGRAM_DISCOVERY_SESSION_PATH"),
        "channel": os.getenv("TELEGRAM_DISCOVERY_CHANNEL") or "https://t.me/PhoenixNewsEN",
        "proxy": os.getenv("TELEGRAM_DISCOVERY_PROXY") or "auto",
        "poll_interval_seconds": int(os.getenv("TELEGRAM_DISCOVERY_POLL_INTERVAL_SECONDS") or 30),
        "retry_delay_seconds": int(os.getenv("TELEGRAM_DISCOVERY_RETRY_DELAY_SECONDS") or 120),
        "retry_max_attempts": int(os.getenv("TELEGRAM_DISCOVERY_RETRY_MAX_ATTEMPTS") or 3),
        "timeout_seconds": float(os.getenv("TELEGRAM_DISCOVERY_TIMEOUT_SECONDS") or 20.0),
        "connection_retries": int(os.getenv("TELEGRAM_DISCOVERY_CONNECTION_RETRIES") or 3),
    }
    try:
        return TelegramDiscoverySettings.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"Invalid Telegram discovery settings: {exc}") from exc


class XCaptureWorkerSettings(BaseModel):
    attempt_retention_days: int = Field(default=1, ge=1, le=3650)
    processing_freshness_window_seconds: int = Field(
        default=DEFAULT_PROCESSING_FRESHNESS_WINDOW_SECONDS,
        ge=1,
        le=86400,
    )
    config_reload_interval_seconds: float = Field(default=30.0, ge=5.0, le=3600.0)
    min_request_interval_seconds: float = Field(default=0.05, ge=0.0, le=5.0)
    detail_workers: int = Field(default=8, ge=1, le=32)
    timeline_retries: int = Field(default=1, ge=0, le=3)
    timeline_retry_delay_seconds: float = Field(default=0.35, ge=0.0, le=5.0)
    timeline_timeout_seconds: float = Field(default=7.0, ge=1.0, le=60.0)
    timeline_mode: Literal["auto", "primary", "id_with_replies"] = "auto"
    primary_circuit_failure_threshold: int = Field(default=3, ge=1, le=20)
    primary_circuit_cooldown_seconds: float = Field(default=300.0, ge=0.0, le=3600.0)
    list_enabled: bool = True
    list_auth_env_file: str | None = None
    list_id: str | None = None
    list_auth_token: str | None = None
    list_ct0: str | None = None
    list_poll_interval_seconds: float = Field(default=10.0, ge=1.0, le=300.0)
    list_poll_jitter_seconds: float = Field(default=1.5, ge=0.0, le=60.0)
    list_timeout_seconds: float = Field(default=15.0, ge=2.0, le=60.0)
    list_transient_cooldown_seconds: float = Field(default=300.0, ge=5.0, le=7200.0)
    list_auth_cooldown_seconds: float = Field(default=1800.0, ge=30.0, le=86400.0)
    list_members_file: str | None = None


def load_x_capture_worker_settings() -> XCaptureWorkerSettings:
    load_dotenv()
    from packages.x_capture.list_ssr import load_x_list_auth_env

    raw_timeline_mode = str(os.getenv("X_CAPTURE_TIMELINE_MODE") or "auto").strip().lower()
    raw_failure_threshold = os.getenv("X_CAPTURE_PRIMARY_CIRCUIT_FAILURE_THRESHOLD")
    raw_cooldown_seconds = os.getenv("X_CAPTURE_PRIMARY_CIRCUIT_COOLDOWN_SECONDS")
    raw_list_enabled = str(os.getenv("X_CAPTURE_LIST_ENABLED") or "true").strip().lower()
    list_auth_env_file = (os.getenv("X_CAPTURE_LIST_AUTH_ENV_FILE") or "").strip() or None
    file_env = load_x_list_auth_env(list_auth_env_file) if list_auth_env_file else {}
    list_id = (
        os.getenv("X_CAPTURE_LIST_ID")
        or os.getenv("X_LIST_ID")
        or file_env.get("X_CAPTURE_LIST_ID")
        or file_env.get("X_LIST_ID")
        or ""
    ).strip() or None
    list_auth_token = (
        os.getenv("X_CAPTURE_LIST_AUTH_TOKEN")
        or os.getenv("X_AUTH_TOKEN")
        or file_env.get("X_CAPTURE_LIST_AUTH_TOKEN")
        or file_env.get("X_AUTH_TOKEN")
        or ""
    ).strip() or None
    list_ct0 = (
        os.getenv("X_CAPTURE_LIST_CT0")
        or os.getenv("X_CT0")
        or file_env.get("X_CAPTURE_LIST_CT0")
        or file_env.get("X_CT0")
        or ""
    ).strip() or None
    raw_list_jitter = os.getenv("X_CAPTURE_LIST_POLL_JITTER_SECONDS")
    payload = {
        "attempt_retention_days": os.getenv("X_CAPTURE_ATTEMPT_RETENTION_DAYS") or 1,
        "processing_freshness_window_seconds": (
            os.getenv("PROCESSING_FRESHNESS_WINDOW_SECONDS") or DEFAULT_PROCESSING_FRESHNESS_WINDOW_SECONDS
        ),
        "config_reload_interval_seconds": os.getenv("X_CAPTURE_CONFIG_RELOAD_INTERVAL_SECONDS") or 30.0,
        "min_request_interval_seconds": os.getenv("X_CAPTURE_MIN_REQUEST_INTERVAL_SECONDS") or 0.05,
        "detail_workers": os.getenv("X_CAPTURE_DETAIL_WORKERS") or 8,
        "timeline_retries": os.getenv("X_CAPTURE_TIMELINE_RETRIES") or 1,
        "timeline_retry_delay_seconds": os.getenv("X_CAPTURE_TIMELINE_RETRY_DELAY_SECONDS") or 0.35,
        "timeline_timeout_seconds": os.getenv("X_CAPTURE_TIMELINE_TIMEOUT_SECONDS") or 7.0,
        "timeline_mode": raw_timeline_mode or "auto",
        "primary_circuit_failure_threshold": (
            3 if raw_failure_threshold is None or not raw_failure_threshold.strip() else raw_failure_threshold
        ),
        "primary_circuit_cooldown_seconds": (
            300.0 if raw_cooldown_seconds is None or not raw_cooldown_seconds.strip() else raw_cooldown_seconds
        ),
        "list_enabled": raw_list_enabled not in {"0", "false", "no", "off"},
        "list_auth_env_file": list_auth_env_file,
        "list_id": list_id,
        "list_auth_token": list_auth_token,
        "list_ct0": list_ct0,
        "list_poll_interval_seconds": os.getenv("X_CAPTURE_LIST_POLL_INTERVAL_SECONDS") or 10.0,
        "list_poll_jitter_seconds": (
            1.5 if raw_list_jitter is None or not raw_list_jitter.strip() else raw_list_jitter
        ),
        "list_timeout_seconds": os.getenv("X_CAPTURE_LIST_TIMEOUT_SECONDS") or 15.0,
        "list_transient_cooldown_seconds": os.getenv("X_CAPTURE_LIST_TRANSIENT_COOLDOWN_SECONDS") or 300.0,
        "list_auth_cooldown_seconds": os.getenv("X_CAPTURE_LIST_AUTH_COOLDOWN_SECONDS") or 1800.0,
        "list_members_file": (os.getenv("X_CAPTURE_LIST_MEMBERS_FILE") or "").strip() or None,
    }
    try:
        return XCaptureWorkerSettings.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"Invalid X capture worker settings: {exc}") from exc


class MarketBriefSettings(BaseModel):
    watchlist: list[str] = Field(default_factory=lambda: list(DEFAULT_WATCHLIST))
    market_data_sources: list[Literal["yahoo_quote", "yahoo_chart", "finnhub"]] = Field(
        default_factory=lambda: ["yahoo_quote", "yahoo_chart", "finnhub"]
    )
    yahoo_symbol_overrides: dict[str, str] = Field(
        default_factory=lambda: {
            "SPX": "^GSPC",
            "VIX": "^VIX",
            "IXIC": "^IXIC",
            "DJI": "^DJI",
        }
    )
    finnhub_api_key: str | None = None
    finnhub_symbol_overrides: dict[str, str] = Field(
        default_factory=lambda: {
            "SPX": "^GSPC",
            "VIX": "^VIX",
            "IXIC": "^IXIC",
            "DJI": "^DJI",
        }
    )
    min_valid_ai_stocks: int = Field(
        default=10,
        ge=1,
        le=100,
        validation_alias=AliasChoices("min_valid_ai_stocks", "min_valid_crypto_stocks"),
        serialization_alias="min_valid_ai_stocks",
    )
    min_valid_indices: int = Field(default=0, ge=0, le=4)
    max_quote_age_minutes: int = Field(default=10, ge=1, le=1440)
    push_endpoint: HttpUrl = "http://47.113.217.70:8501/push/data"
    dry_run: bool = True
    request_timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)
    retry: RetrySettings = Field(default_factory=RetrySettings)
    log_retention_days: int = Field(default=30, ge=1, le=3650)

    @field_validator("watchlist")
    @classmethod
    def normalize_watchlist(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for item in value:
            symbol = item.strip().upper()
            if not symbol or symbol in seen:
                continue
            seen.add(symbol)
            result.append(symbol)
        if not result:
            raise ValueError("watchlist cannot be empty")
        return result

    @field_validator("market_data_sources")
    @classmethod
    def normalize_market_data_sources(
        cls,
        value: list[Literal["yahoo_quote", "yahoo_chart", "finnhub"]],
    ) -> list[Literal["yahoo_quote", "yahoo_chart", "finnhub"]]:
        result = list(dict.fromkeys(value))
        if not result:
            raise ValueError("market_data_sources cannot be empty")
        return result

    @field_validator("yahoo_symbol_overrides")
    @classmethod
    def normalize_overrides(cls, value: dict[str, str]) -> dict[str, str]:
        return {key.strip().upper(): symbol.strip() for key, symbol in value.items() if key and symbol}

    @field_validator("finnhub_symbol_overrides")
    @classmethod
    def normalize_provider_overrides(cls, value: dict[str, str]) -> dict[str, str]:
        return {key.strip().upper(): symbol.strip().upper() for key, symbol in value.items() if key and symbol}


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON config: {path}") from exc


def load_settings(config_path: str | None = None) -> MarketBriefSettings:
    load_dotenv()
    paths = get_paths()
    raw_path = Path(config_path).resolve() if config_path else paths.market_brief_config_path
    payload = _apply_common_env(_load_json(raw_path))

    try:
        return MarketBriefSettings.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"Invalid market brief settings in {raw_path}: {exc}") from exc


BriefKind = Literal["close", "premarket", "open"]


DEFAULT_GATE_TRADFI_SYMBOLS = {
    "XAUUSD": "黄金",
    "XAGUSD": "白银",
    "USDCNH": "美元兑离岸人民币",
    "USDJPY": "美元兑日元",
    "EUSTX50": "欧洲50指数",
    "UK100": "英国富时100指数",
    "GER40": "德国DAX40指数",
    "XTIUSD": "WTI 原油",
    "XBRUSD": "布伦特原油",
}


class GateTradfiSettings(BaseModel):
    tradfi_symbols: dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_GATE_TRADFI_SYMBOLS))
    push_endpoint: HttpUrl = "http://47.113.217.70:8501/push/data"
    dry_run: bool = True
    request_timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)
    retry: RetrySettings = Field(default_factory=RetrySettings)
    log_retention_days: int = Field(default=30, ge=1, le=3650)

    @field_validator("tradfi_symbols")
    @classmethod
    def normalize_tradfi_symbols(cls, value: dict[str, str]) -> dict[str, str]:
        result = {key.strip().upper(): display.strip() for key, display in value.items() if key and display}
        if not result:
            raise ValueError("tradfi_symbols cannot be empty")
        return result


def _apply_common_env(payload: dict) -> dict:
    endpoint = os.getenv("ODAILY_PUSH_ENDPOINT")
    if endpoint:
        payload["push_endpoint"] = endpoint
    dry_run = os.getenv("ODAILY_DRY_RUN")
    if dry_run is not None:
        payload["dry_run"] = dry_run.strip().lower() not in {"0", "false", "no", "off"}
    finnhub_api_key = os.getenv("FINNHUB_API_KEY")
    if finnhub_api_key:
        payload["finnhub_api_key"] = finnhub_api_key.strip()
    return payload


def load_gate_settings(config_path: str | None = None) -> GateTradfiSettings:
    load_dotenv()
    paths = get_paths()
    raw_path = Path(config_path).resolve() if config_path else paths.gate_tradfi_config_path
    payload = _apply_common_env(_load_json(raw_path))

    try:
        return GateTradfiSettings.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"Invalid Gate TradFi settings in {raw_path}: {exc}") from exc


GateBriefKind = Literal["morning", "open"]


class XProcessingSettings(BaseModel):
    openai_api_key: str | None = None
    openai_base_url: HttpUrl = "https://api.openai.com/v1"
    openai_api_style: Literal["responses", "chat_completions"] = "responses"
    judge_openai_api_key: str | None = None
    judge_openai_base_url: HttpUrl | None = None
    judge_openai_api_style: Literal["responses", "chat_completions"] | None = None
    judge_omit_reasoning_effort: bool = False
    judge_chat_response_format_mode: Literal["json_schema", "json_object"] = "json_schema"
    judge_append_json_schema_to_prompt: bool = False
    judge_model: str = DEFAULT_DEEPSEEK_REVIEW_MODEL
    judge_reasoning_effort: str = "low"
    writer_model: str = DEFAULT_GPT_WRITER_MODEL
    writer_reasoning_effort: str = "medium"
    media_writer_reasoning_effort: str | None = None
    mixed_source_writer_model: str | None = DEFAULT_DEEPSEEK_FAST_MODEL
    mixed_source_writer_reasoning_effort: str | None = "none"
    writer_fallback_model: str | None = None
    writer_fallback_reasoning_effort: str | None = None
    hyperliquid_writer_reasoning_effort: str = "high"
    publisher_model: str = DEFAULT_GPT_WRITER_MODEL
    publisher_reasoning_effort: str = "medium"
    publisher_fallback_model: str | None = None
    publisher_fallback_reasoning_effort: str | None = None
    dashscope_api_key: str | None = None
    search_embedding_model: str = "text-embedding-v4"
    search_embedding_base_url: HttpUrl = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    search_window_hours: int = Field(default=24, ge=1, le=168)
    search_duplicate_threshold: float = Field(default=0.88, ge=0.0, le=1.0)
    search_ai_review_model: str = DEFAULT_DEEPSEEK_REVIEW_MODEL
    search_ai_review_reasoning_effort: str = "low"
    search_ai_review_openai_api_key: str | None = None
    search_ai_review_openai_base_url: HttpUrl | None = None
    search_ai_review_openai_api_style: Literal["responses", "chat_completions"] | None = None
    search_ai_review_omit_reasoning_effort: bool = True
    search_ai_review_omit_response_format: bool = False
    search_ai_review_chat_response_format_mode: Literal["json_schema", "json_object"] = "json_schema"
    search_ai_review_append_json_schema_to_prompt: bool = False
    search_ai_review_threshold: float = Field(default=0.65, ge=0.0, le=1.0)
    search_batch_ai_review_threshold: float = Field(default=0.60, ge=0.0, le=1.0)
    search_odaily_review_limit: int = Field(default=3, ge=1, le=20)
    search_candidate_review_limit: int = Field(default=5, ge=1, le=20)
    search_recent_processed_seconds: int = Field(default=86400, ge=60, le=86400)
    search_cache_refresh_seconds: int = Field(default=30, ge=5, le=3600)
    search_cache_cleanup_interval_seconds: int = Field(default=21600, ge=300, le=604800)
    search_cache_short_retention_days: int = Field(default=2, ge=1, le=30)
    search_cache_reference_retention_days: int = Field(default=8, ge=2, le=90)
    push_endpoint: HttpUrl = "http://47.113.217.70:8501/push/data"
    dry_run: bool = False
    request_timeout_seconds: float = Field(default=DEFAULT_AI_REQUEST_TIMEOUT_SECONDS, gt=0.0, le=180.0)
    writer_request_timeout_seconds: float = Field(default=DEFAULT_AI_REQUEST_TIMEOUT_SECONDS, gt=0.0, le=180.0)
    retry: RetrySettings = Field(default_factory=RetrySettings)
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    telegram_message_thread_id: int | None = None
    telegram_timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)
    processing_freshness_window_seconds: int = Field(
        default=DEFAULT_PROCESSING_FRESHNESS_WINDOW_SECONDS,
        ge=1,
        le=86400,
    )


class LocalPipelineSettings(BaseModel):
    max_attempts: int = Field(default=3, ge=1, le=100)
    equity_fast_workers: int = Field(default=2, ge=0, le=4)


def load_local_pipeline_settings() -> LocalPipelineSettings:
    load_dotenv()
    raw_fast = (os.getenv("LOCAL_PIPELINE_EQUITY_FAST_WORKERS") or "").strip()
    payload = {
        "max_attempts": int(os.getenv("LOCAL_PIPELINE_MAX_ATTEMPTS") or 3),
        "equity_fast_workers": int(raw_fast) if raw_fast else 2,
    }
    try:
        return LocalPipelineSettings.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"Invalid local pipeline settings: {exc}") from exc


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() not in {"0", "false", "no", "off"}


def _llm_api_key() -> str | None:
    return os.getenv("ODAILY_LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or None


def _llm_base_url(*specific_names: str) -> str:
    for name in specific_names:
        value = os.getenv(name)
        if value:
            return value
    return os.getenv("ODAILY_LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL") or DEFAULT_OPENAI_BASE_URL


def _llm_api_style(*specific_names: str) -> str:
    for name in specific_names:
        value = os.getenv(name)
        if value:
            return value
    return (
        os.getenv("ODAILY_LLM_API_STYLE")
        or os.getenv("X_PROCESS_OPENAI_API_STYLE")
        or ("chat_completions" if os.getenv("ODAILY_LLM_BASE_URL") else "responses")
    )


def _llm_fast_model(*specific_names: str) -> str:
    for name in specific_names:
        value = os.getenv(name)
        if value:
            return value
    return DEFAULT_DEEPSEEK_FAST_MODEL if os.getenv("ODAILY_LLM_BASE_URL") else "deepseek-v4-flash"


def _llm_writer_model(*specific_names: str) -> str:
    for name in specific_names:
        value = os.getenv(name)
        if value:
            return value
    return DEFAULT_GPT_WRITER_MODEL if os.getenv("ODAILY_LLM_BASE_URL") else "gpt-6-luna"


def _llm_deepseek_review_model(*specific_names: str) -> str:
    for name in specific_names:
        value = os.getenv(name)
        if value:
            return value
    return DEFAULT_DEEPSEEK_REVIEW_MODEL if os.getenv("ODAILY_LLM_BASE_URL") else "deepseek-v4-flash"


def _llm_auditor_model(*specific_names: str) -> str:
    for name in specific_names:
        value = os.getenv(name)
        if value:
            return value
    return DEFAULT_GPT_AUDITOR_MODEL


def load_x_processing_settings() -> XProcessingSettings:
    load_dotenv()
    judge_base_url = os.getenv("X_PROCESS_JUDGE_OPENAI_BASE_URL") or None
    judge_model = _llm_deepseek_review_model("X_PROCESS_JUDGE_MODEL")
    search_review_base_url = os.getenv("SEARCH_AI_REVIEW_OPENAI_BASE_URL") or None
    search_review_model = _llm_deepseek_review_model("SEARCH_AI_REVIEW_MODEL")
    payload = {
        "openai_api_key": _llm_api_key(),
        "openai_base_url": _llm_base_url("X_PROCESS_OPENAI_BASE_URL"),
        "openai_api_style": _llm_api_style(),
        "judge_openai_api_key": (
            os.getenv("X_PROCESS_JUDGE_OPENAI_API_KEY")
            or (
                os.getenv("DEEPSEEK_API_KEY")
                or os.getenv("DEEPSEEK_API")
                or os.getenv("DeepSeek_API")
                if judge_base_url and "deepseek" in judge_base_url.lower()
                else None
            )
        ),
        "judge_openai_base_url": judge_base_url,
        "judge_openai_api_style": os.getenv("X_PROCESS_JUDGE_OPENAI_API_STYLE") or None,
        "judge_omit_reasoning_effort": _env_bool("X_PROCESS_JUDGE_OMIT_REASONING_EFFORT", False),
        "judge_chat_response_format_mode": os.getenv("X_PROCESS_JUDGE_CHAT_RESPONSE_FORMAT_MODE") or "json_schema",
        "judge_append_json_schema_to_prompt": _env_bool("X_PROCESS_JUDGE_APPEND_JSON_SCHEMA_TO_PROMPT", False),
        "judge_model": judge_model,
        "judge_reasoning_effort": os.getenv("X_PROCESS_JUDGE_REASONING_EFFORT") or "low",
        "writer_model": _llm_writer_model("X_PROCESS_WRITER_MODEL"),
        "writer_reasoning_effort": os.getenv("X_PROCESS_WRITER_REASONING_EFFORT") or "medium",
        "media_writer_reasoning_effort": (
            (os.getenv("X_PROCESS_MEDIA_WRITER_REASONING_EFFORT") or "").strip() or None
        ),
        "mixed_source_writer_model": (
            (os.getenv("X_PROCESS_MIXED_SOURCE_WRITER_MODEL") or "").strip() or DEFAULT_DEEPSEEK_FAST_MODEL
        ),
        "mixed_source_writer_reasoning_effort": (
            (os.getenv("X_PROCESS_MIXED_SOURCE_WRITER_REASONING_EFFORT") or "").strip() or "none"
        ),
        "writer_fallback_model": (os.getenv("X_PROCESS_WRITER_FALLBACK_MODEL") or "").strip() or None,
        "writer_fallback_reasoning_effort": (
            (os.getenv("X_PROCESS_WRITER_FALLBACK_REASONING_EFFORT") or "").strip() or None
        ),
        "hyperliquid_writer_reasoning_effort": os.getenv("X_PROCESS_HYPERLIQUID_WRITER_REASONING_EFFORT") or "high",
        "publisher_model": _llm_writer_model("X_PROCESS_PUBLISHER_MODEL"),
        "publisher_reasoning_effort": os.getenv("X_PROCESS_PUBLISHER_REASONING_EFFORT") or "medium",
        "publisher_fallback_model": (os.getenv("X_PROCESS_PUBLISHER_FALLBACK_MODEL") or "").strip() or None,
        "publisher_fallback_reasoning_effort": (
            (os.getenv("X_PROCESS_PUBLISHER_FALLBACK_REASONING_EFFORT") or "").strip() or None
        ),
        "dashscope_api_key": os.getenv("DASHSCOPE_API_KEY") or None,
        "search_embedding_model": os.getenv("SEARCH_EMBEDDING_MODEL") or "text-embedding-v4",
        "search_embedding_base_url": os.getenv("SEARCH_EMBEDDING_BASE_URL") or "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "search_window_hours": int(os.getenv("SEARCH_WINDOW_HOURS") or 24),
        "search_duplicate_threshold": float(os.getenv("SEARCH_DUPLICATE_THRESHOLD") or 0.88),
        "search_ai_review_model": search_review_model,
        "search_ai_review_reasoning_effort": os.getenv("SEARCH_AI_REVIEW_REASONING_EFFORT") or "low",
        "search_ai_review_openai_api_key": (
            os.getenv("SEARCH_AI_REVIEW_OPENAI_API_KEY")
            or (
                os.getenv("DEEPSEEK_API_KEY")
                or os.getenv("DEEPSEEK_API")
                or os.getenv("DeepSeek_API")
                if search_review_base_url and "deepseek" in search_review_base_url.lower()
                else None
            )
        ),
        "search_ai_review_openai_base_url": search_review_base_url,
        "search_ai_review_openai_api_style": os.getenv("SEARCH_AI_REVIEW_OPENAI_API_STYLE") or None,
        "search_ai_review_omit_reasoning_effort": _env_bool("SEARCH_AI_REVIEW_OMIT_REASONING_EFFORT", True),
        "search_ai_review_omit_response_format": _env_bool(
            "SEARCH_AI_REVIEW_OMIT_RESPONSE_FORMAT", False
        ),
        "search_ai_review_chat_response_format_mode": (
            os.getenv("SEARCH_AI_REVIEW_CHAT_RESPONSE_FORMAT_MODE") or "json_schema"
        ),
        "search_ai_review_append_json_schema_to_prompt": _env_bool(
            "SEARCH_AI_REVIEW_APPEND_JSON_SCHEMA_TO_PROMPT", False
        ),
        "search_ai_review_threshold": float(os.getenv("SEARCH_AI_REVIEW_THRESHOLD") or 0.65),
        "search_batch_ai_review_threshold": float(
            os.getenv("SEARCH_BATCH_AI_REVIEW_THRESHOLD") or 0.60
        ),
        "search_odaily_review_limit": int(os.getenv("SEARCH_ODAILY_REVIEW_LIMIT") or 3),
        "search_candidate_review_limit": int(os.getenv("SEARCH_CANDIDATE_REVIEW_LIMIT") or 5),
        "search_recent_processed_seconds": int(os.getenv("SEARCH_RECENT_PROCESSED_SECONDS") or 86400),
        "search_cache_refresh_seconds": int(os.getenv("SEARCH_CACHE_REFRESH_SECONDS") or 30),
        "search_cache_cleanup_interval_seconds": int(
            os.getenv("SEARCH_CACHE_CLEANUP_INTERVAL_SECONDS") or 21600
        ),
        "search_cache_short_retention_days": int(os.getenv("SEARCH_CACHE_SHORT_RETENTION_DAYS") or 2),
        "search_cache_reference_retention_days": int(
            os.getenv("SEARCH_CACHE_REFERENCE_RETENTION_DAYS") or 8
        ),
        "push_endpoint": os.getenv("X_PROCESS_PUSH_ENDPOINT") or os.getenv("ODAILY_PUSH_ENDPOINT") or "http://47.113.217.70:8501/push/data",
        "dry_run": _env_bool("X_PROCESS_DRY_RUN", False),
        "request_timeout_seconds": float(
            os.getenv("X_PROCESS_REQUEST_TIMEOUT_SECONDS") or DEFAULT_AI_REQUEST_TIMEOUT_SECONDS
        ),
        "writer_request_timeout_seconds": float(
            os.getenv("X_PROCESS_WRITER_REQUEST_TIMEOUT_SECONDS") or DEFAULT_AI_REQUEST_TIMEOUT_SECONDS
        ),
        "retry": {
            "max_attempts": int(os.getenv("X_PROCESS_MAX_ATTEMPTS") or 3),
            "backoff_seconds": float(os.getenv("X_PROCESS_BACKOFF_SECONDS") or 1.0),
        },
        "telegram_bot_token": os.getenv("TELEGRAM_BOT_TOKEN") or None,
        "telegram_chat_id": os.getenv("TELEGRAM_CHAT_ID") or None,
        "telegram_message_thread_id": os.getenv("TELEGRAM_MESSAGE_THREAD_ID") or None,
        "telegram_timeout_seconds": float(os.getenv("TELEGRAM_TIMEOUT_SECONDS") or 10.0),
        "processing_freshness_window_seconds": (
            os.getenv("PROCESSING_FRESHNESS_WINDOW_SECONDS") or DEFAULT_PROCESSING_FRESHNESS_WINDOW_SECONDS
        ),
    }
    try:
        return XProcessingSettings.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"Invalid X processing settings: {exc}") from exc


class ExternalMediaAlertSettings(BaseModel):
    openai_api_key: str | None = None
    openai_base_url: HttpUrl = "https://api.openai.com/v1"
    openai_api_style: Literal["responses", "chat_completions"] = "responses"
    domain_judge_model: str = DEFAULT_EXTERNAL_MEDIA_ALERT_DOMAIN_JUDGE_MODEL
    dashscope_api_key: str | None = None
    search_embedding_model: str = "text-embedding-v4"
    search_embedding_base_url: HttpUrl = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    search_window_hours: int = Field(default=168, ge=1, le=720)
    search_duplicate_threshold: float = Field(default=0.88, ge=0.0, le=1.0)
    search_ai_review_threshold: float = Field(default=0.72, ge=0.0, le=1.0)
    request_timeout_seconds: float = Field(default=DEFAULT_AI_REQUEST_TIMEOUT_SECONDS, gt=0.0, le=180.0)
    retry: RetrySettings = Field(default_factory=RetrySettings)
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    telegram_message_thread_id: int | None = None
    telegram_timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)


def load_external_media_alert_settings() -> ExternalMediaAlertSettings:
    load_dotenv()
    payload = {
        "openai_api_key": _llm_api_key(),
        "openai_base_url": _llm_base_url("EXTERNAL_MEDIA_ALERT_OPENAI_BASE_URL", "X_PROCESS_OPENAI_BASE_URL"),
        "openai_api_style": _llm_api_style("EXTERNAL_MEDIA_ALERT_OPENAI_API_STYLE"),
        "domain_judge_model": (
            os.getenv("EXTERNAL_MEDIA_ALERT_DOMAIN_JUDGE_MODEL")
            or DEFAULT_EXTERNAL_MEDIA_ALERT_DOMAIN_JUDGE_MODEL
        ),
        "dashscope_api_key": os.getenv("DASHSCOPE_API_KEY") or None,
        "search_embedding_model": os.getenv("EXTERNAL_MEDIA_ALERT_SEARCH_EMBEDDING_MODEL") or os.getenv("SEARCH_EMBEDDING_MODEL") or "text-embedding-v4",
        "search_embedding_base_url": (
            os.getenv("EXTERNAL_MEDIA_ALERT_SEARCH_EMBEDDING_BASE_URL")
            or os.getenv("SEARCH_EMBEDDING_BASE_URL")
            or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        ),
        "search_window_hours": int(os.getenv("EXTERNAL_MEDIA_ALERT_SEARCH_WINDOW_HOURS") or 168),
        "search_duplicate_threshold": float(
            os.getenv("EXTERNAL_MEDIA_ALERT_SEARCH_DUPLICATE_THRESHOLD")
            or os.getenv("SEARCH_DUPLICATE_THRESHOLD")
            or 0.88
        ),
        "search_ai_review_threshold": float(
            os.getenv("EXTERNAL_MEDIA_ALERT_SEARCH_AI_REVIEW_THRESHOLD")
            or os.getenv("SEARCH_AI_REVIEW_THRESHOLD")
            or 0.72
        ),
        "request_timeout_seconds": float(
            os.getenv("EXTERNAL_MEDIA_ALERT_REQUEST_TIMEOUT_SECONDS")
            or os.getenv("X_PROCESS_REQUEST_TIMEOUT_SECONDS")
            or DEFAULT_AI_REQUEST_TIMEOUT_SECONDS
        ),
        "retry": {
            "max_attempts": int(
                os.getenv("EXTERNAL_MEDIA_ALERT_MAX_ATTEMPTS")
                or os.getenv("X_PROCESS_MAX_ATTEMPTS")
                or 3
            ),
            "backoff_seconds": float(
                os.getenv("EXTERNAL_MEDIA_ALERT_BACKOFF_SECONDS")
                or os.getenv("X_PROCESS_BACKOFF_SECONDS")
                or 1.0
            ),
        },
        "telegram_bot_token": os.getenv("TELEGRAM_BOT_TOKEN") or None,
        "telegram_chat_id": os.getenv("TELEGRAM_CHAT_ID") or None,
        "telegram_message_thread_id": (
            os.getenv("EXTERNAL_MEDIA_ALERT_TELEGRAM_MESSAGE_THREAD_ID")
            or os.getenv("TELEGRAM_MESSAGE_THREAD_ID")
            or None
        ),
        "telegram_timeout_seconds": float(os.getenv("TELEGRAM_TIMEOUT_SECONDS") or 10.0),
    }
    try:
        return ExternalMediaAlertSettings.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"Invalid external media alert settings: {exc}") from exc


class CompetitorMonitorSettings(BaseModel):
    blockbeats_api_key: str | None = None
    blockbeats_auto_register_enabled: bool = True
    blockbeats_registration_timeout_seconds: int = Field(default=120, ge=30, le=900)
    blockbeats_auto_register_cooldown_seconds: int = Field(default=3600, ge=60, le=86400)
    fetch_interval_seconds: int = Field(default=60, ge=10, le=3600)
    request_timeout_seconds: float = Field(default=DEFAULT_AI_REQUEST_TIMEOUT_SECONDS, gt=0.0, le=180.0)
    event_assignment_timeout_seconds: int = Field(default=240, ge=30, le=1800)
    retry: RetrySettings = Field(default_factory=RetrySettings)
    openai_api_key: str | None = None
    openai_base_url: HttpUrl = "https://api.openai.com/v1"
    openai_api_style: Literal["responses", "chat_completions"] = "responses"
    event_review_model: str = DEFAULT_DEEPSEEK_FAST_MODEL
    event_review_reasoning_effort: str | None = None
    dashscope_api_key: str | None = None
    event_embedding_model: str = "text-embedding-v4"
    event_embedding_base_url: HttpUrl = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    event_window_hours: int = Field(default=6, ge=1, le=168)
    event_duplicate_threshold: float = Field(default=0.88, ge=0.0, le=1.0)
    event_ai_review_threshold: float = Field(default=0.72, ge=0.0, le=1.0)
    processing_freshness_window_seconds: int = Field(
        default=DEFAULT_PROCESSING_FRESHNESS_WINDOW_SECONDS,
        ge=1,
        le=86400,
    )


def load_competitor_monitor_settings() -> CompetitorMonitorSettings:
    load_dotenv()
    payload = {
        "blockbeats_api_key": os.getenv("BLOCKBEATS_API_KEY") or None,
        "blockbeats_auto_register_enabled": _env_bool("BLOCKBEATS_AUTO_REGISTER_ENABLED", default=True),
        "blockbeats_registration_timeout_seconds": int(os.getenv("BLOCKBEATS_REGISTRATION_TIMEOUT_SECONDS") or 120),
        "blockbeats_auto_register_cooldown_seconds": int(os.getenv("BLOCKBEATS_AUTO_REGISTER_COOLDOWN_SECONDS") or 3600),
        "fetch_interval_seconds": int(os.getenv("COMPETITOR_FETCH_INTERVAL_SECONDS") or 60),
        "request_timeout_seconds": float(
            os.getenv("COMPETITOR_REQUEST_TIMEOUT_SECONDS") or DEFAULT_AI_REQUEST_TIMEOUT_SECONDS
        ),
        "event_assignment_timeout_seconds": int(os.getenv("COMPETITOR_EVENT_ASSIGNMENT_TIMEOUT_SECONDS") or 240),
        "retry": {
            "max_attempts": int(os.getenv("COMPETITOR_MAX_ATTEMPTS") or 3),
            "backoff_seconds": float(os.getenv("COMPETITOR_BACKOFF_SECONDS") or 1.0),
        },
        "openai_api_key": _llm_api_key(),
        "openai_base_url": _llm_base_url("COMPETITOR_OPENAI_BASE_URL", "X_PROCESS_OPENAI_BASE_URL"),
        "openai_api_style": _llm_api_style("COMPETITOR_OPENAI_API_STYLE"),
        "event_review_model": _llm_fast_model("COMPETITOR_EVENT_REVIEW_MODEL"),
        "event_review_reasoning_effort": (os.getenv("COMPETITOR_EVENT_REVIEW_REASONING_EFFORT") or "").strip() or None,
        "dashscope_api_key": os.getenv("DASHSCOPE_API_KEY") or None,
        "event_embedding_model": os.getenv("COMPETITOR_EVENT_EMBEDDING_MODEL") or os.getenv("SEARCH_EMBEDDING_MODEL") or "text-embedding-v4",
        "event_embedding_base_url": (
            os.getenv("COMPETITOR_EVENT_EMBEDDING_BASE_URL")
            or os.getenv("SEARCH_EMBEDDING_BASE_URL")
            or "https://dashscope.aliyuncs.com/compatible-mode/v1"
        ),
        "event_window_hours": int(os.getenv("COMPETITOR_EVENT_WINDOW_HOURS") or os.getenv("SEARCH_WINDOW_HOURS") or 6),
        "event_duplicate_threshold": float(
            os.getenv("COMPETITOR_EVENT_DUPLICATE_THRESHOLD") or os.getenv("SEARCH_DUPLICATE_THRESHOLD") or 0.88
        ),
        "event_ai_review_threshold": float(
            os.getenv("COMPETITOR_EVENT_AI_REVIEW_THRESHOLD") or os.getenv("SEARCH_AI_REVIEW_THRESHOLD") or 0.72
        ),
        "processing_freshness_window_seconds": (
            os.getenv("PROCESSING_FRESHNESS_WINDOW_SECONDS") or DEFAULT_PROCESSING_FRESHNESS_WINDOW_SECONDS
        ),
    }
    try:
        return CompetitorMonitorSettings.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"Invalid competitor monitor settings: {exc}") from exc


class WhaleWatchSettings(BaseModel):
    interval_seconds: int = Field(default=60, ge=10, le=3600)
    chain_keys: tuple[str, ...] = ("ethereum", "base")
    request_timeout_seconds: float = Field(default=20.0, gt=0.0, le=180.0)
    retry: RetrySettings = Field(default_factory=RetrySettings)
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    telegram_message_thread_id: int | None = None
    telegram_timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)


def load_whale_watch_settings() -> WhaleWatchSettings:
    load_dotenv()
    raw_chain_keys = os.getenv("WHALE_WATCH_CHAIN_KEYS") or "ethereum,base"
    chain_keys = tuple(item.strip() for item in raw_chain_keys.split(",") if item.strip())
    payload = {
        "interval_seconds": int(os.getenv("WHALE_WATCH_INTERVAL_SECONDS") or 60),
        "chain_keys": chain_keys or ("ethereum", "base"),
        "request_timeout_seconds": float(os.getenv("WHALE_WATCH_REQUEST_TIMEOUT_SECONDS") or 20.0),
        "retry": {
            "max_attempts": int(os.getenv("WHALE_WATCH_MAX_ATTEMPTS") or 3),
            "backoff_seconds": float(os.getenv("WHALE_WATCH_BACKOFF_SECONDS") or 1.0),
        },
        "telegram_bot_token": os.getenv("TELEGRAM_BOT_TOKEN") or None,
        "telegram_chat_id": os.getenv("TELEGRAM_CHAT_ID") or None,
        "telegram_message_thread_id": (
            os.getenv("WHALE_TELEGRAM_MESSAGE_THREAD_ID")
            or os.getenv("TELEGRAM_MESSAGE_THREAD_ID")
            or None
        ),
        "telegram_timeout_seconds": float(os.getenv("TELEGRAM_TIMEOUT_SECONDS") or 10.0),
    }
    try:
        return WhaleWatchSettings.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"Invalid whale watch settings: {exc}") from exc


class PipelineSupervisorSettings(BaseModel):
    interval_seconds: int = Field(default=60, ge=10, le=3600)
    heartbeat_stale_minutes: int = Field(default=10, ge=1, le=1440)
    task_stuck_minutes: int = Field(default=10, ge=1, le=1440)
    alert_dedup_minutes: int = Field(default=30, ge=1, le=1440)
    failed_window_minutes: int = Field(default=30, ge=1, le=1440)
    failed_threshold: int = Field(default=3, ge=1, le=1000)
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    telegram_message_thread_id: int | None = None
    telegram_timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)
    retry: RetrySettings = Field(default_factory=RetrySettings)


def load_pipeline_supervisor_settings() -> PipelineSupervisorSettings:
    load_dotenv()
    payload = {
        "interval_seconds": int(os.getenv("PIPELINE_SUPERVISOR_INTERVAL_SECONDS") or 60),
        "heartbeat_stale_minutes": int(os.getenv("PIPELINE_SUPERVISOR_HEARTBEAT_STALE_MINUTES") or 10),
        "task_stuck_minutes": int(os.getenv("PIPELINE_SUPERVISOR_TASK_STUCK_MINUTES") or 10),
        "alert_dedup_minutes": int(os.getenv("PIPELINE_SUPERVISOR_ALERT_DEDUP_MINUTES") or 30),
        "failed_window_minutes": int(os.getenv("PIPELINE_SUPERVISOR_FAILED_WINDOW_MINUTES") or 30),
        "failed_threshold": int(os.getenv("PIPELINE_SUPERVISOR_FAILED_THRESHOLD") or 3),
        "telegram_bot_token": os.getenv("TELEGRAM_BOT_TOKEN") or None,
        "telegram_chat_id": os.getenv("TELEGRAM_CHAT_ID") or None,
        "telegram_message_thread_id": os.getenv("TELEGRAM_MESSAGE_THREAD_ID") or None,
        "telegram_timeout_seconds": float(os.getenv("TELEGRAM_TIMEOUT_SECONDS") or 10.0),
        "retry": {
            "max_attempts": int(os.getenv("PIPELINE_SUPERVISOR_MAX_ATTEMPTS") or 3),
            "backoff_seconds": float(os.getenv("PIPELINE_SUPERVISOR_BACKOFF_SECONDS") or 1.0),
        },
    }
    try:
        return PipelineSupervisorSettings.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"Invalid pipeline supervisor settings: {exc}") from exc


class Writer3Settings(BaseModel):
    enabled: bool = False
    openai_api_key: str | None = None
    openai_base_url: HttpUrl = "https://api.openai.com/v1"
    openai_api_style: Literal["responses", "chat_completions"] = "responses"
    analysis_model: str = DEFAULT_DEEPSEEK_FAST_MODEL
    writer_model: str = DEFAULT_GPT_WRITER_MODEL
    writer_reasoning_effort: str = "medium"
    history_days: int = Field(default=90, ge=1, le=365)
    candidate_limit: int = Field(default=20, ge=1, le=100)
    context_candidates: int = Field(default=5, ge=1, le=20)
    current_freshness_window_seconds: int = Field(default=600, ge=1, le=86400)
    request_timeout_seconds: float = Field(default=DEFAULT_AI_REQUEST_TIMEOUT_SECONDS, gt=0.0, le=300.0)
    retry: RetrySettings = Field(default_factory=RetrySettings)
    start_after: str | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    telegram_message_thread_id: int | None = None
    telegram_timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)
    worker_idle_sleep_seconds: float = Field(default=10.0, ge=1.0, le=300.0)


def load_writer3_settings() -> Writer3Settings:
    load_dotenv()
    payload = {
        "enabled": _env_bool("WRITER3_ENABLED", False),
        "openai_api_key": _llm_api_key(),
        "openai_base_url": _llm_base_url("WRITER3_OPENAI_BASE_URL", "X_PROCESS_OPENAI_BASE_URL"),
        "openai_api_style": _llm_api_style("WRITER3_OPENAI_API_STYLE"),
        "analysis_model": _llm_fast_model("WRITER3_ANALYSIS_MODEL"),
        "writer_model": _llm_writer_model("WRITER3_WRITER_MODEL"),
        "writer_reasoning_effort": os.getenv("WRITER3_WRITER_REASONING_EFFORT") or "medium",
        "history_days": int(os.getenv("WRITER3_HISTORY_DAYS") or 90),
        "candidate_limit": int(os.getenv("WRITER3_CANDIDATE_LIMIT") or 20),
        "context_candidates": int(os.getenv("WRITER3_CONTEXT_CANDIDATES") or 5),
        "current_freshness_window_seconds": int(os.getenv("WRITER3_CURRENT_FRESHNESS_WINDOW_SECONDS") or 600),
        "request_timeout_seconds": float(
            os.getenv("WRITER3_REQUEST_TIMEOUT_SECONDS") or DEFAULT_AI_REQUEST_TIMEOUT_SECONDS
        ),
        "retry": {
            "max_attempts": int(os.getenv("WRITER3_MAX_ATTEMPTS") or 3),
            "backoff_seconds": float(os.getenv("WRITER3_BACKOFF_SECONDS") or 1.0),
        },
        "start_after": os.getenv("WRITER3_START_AFTER") or None,
        "telegram_bot_token": os.getenv("TELEGRAM_BOT_TOKEN") or None,
        "telegram_chat_id": os.getenv("TELEGRAM_CHAT_ID") or None,
        "telegram_message_thread_id": os.getenv("WRITER3_TELEGRAM_MESSAGE_THREAD_ID") or None,
        "telegram_timeout_seconds": float(os.getenv("TELEGRAM_TIMEOUT_SECONDS") or 10.0),
        "worker_idle_sleep_seconds": float(os.getenv("WRITER3_WORKER_IDLE_SLEEP_SECONDS") or 10.0),
    }
    try:
        return Writer3Settings.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"Invalid Writer3 settings: {exc}") from exc


class AuditorSettings(BaseModel):
    openai_api_key: str | None = None
    openai_base_url: HttpUrl = "https://sadai.cc/v1"
    openai_api_style: Literal["responses", "chat_completions"] = "responses"
    omit_reasoning_effort: bool = False
    chat_response_format_mode: Literal["json_schema", "json_object"] = "json_schema"
    append_json_schema_to_prompt: bool = False
    model: str = DEFAULT_GPT_AUDITOR_MODEL
    reasoning_effort: str = "medium"
    lookback_minutes: int = Field(default=120, ge=1, le=10080)
    max_items_per_run: int = Field(default=20, ge=1, le=200)
    request_timeout_seconds: float = Field(default=DEFAULT_AI_REQUEST_TIMEOUT_SECONDS, gt=0.0, le=300.0)
    retry: RetrySettings = Field(default_factory=RetrySettings)
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    telegram_message_thread_id: int | None = None
    telegram_timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)
    worker_idle_sleep_seconds: float = Field(default=10.0, ge=1.0, le=300.0)


def load_auditor_settings() -> AuditorSettings:
    load_dotenv()
    auditor_base_url = _llm_base_url("AUDITOR_OPENAI_BASE_URL", "X_PROCESS_OPENAI_BASE_URL")
    auditor_model = _llm_auditor_model("AUDITOR_MODEL")
    payload = {
        "openai_api_key": (
            os.getenv("AUDITOR_OPENAI_API_KEY")
            or (
                os.getenv("DEEPSEEK_API_KEY")
                or os.getenv("DEEPSEEK_API")
                or os.getenv("DeepSeek_API")
                if "deepseek" in auditor_base_url.lower()
                else None
            )
            or _llm_api_key()
            or None
        ),
        "openai_base_url": auditor_base_url,
        "openai_api_style": _llm_api_style("AUDITOR_OPENAI_API_STYLE"),
        "omit_reasoning_effort": _env_bool("AUDITOR_OMIT_REASONING_EFFORT", False),
        "chat_response_format_mode": os.getenv("AUDITOR_CHAT_RESPONSE_FORMAT_MODE") or "json_schema",
        "append_json_schema_to_prompt": _env_bool("AUDITOR_APPEND_JSON_SCHEMA_TO_PROMPT", False),
        "model": auditor_model,
        "reasoning_effort": os.getenv("AUDITOR_REASONING_EFFORT") or "medium",
        "lookback_minutes": int(os.getenv("AUDITOR_LOOKBACK_MINUTES") or 120),
        "max_items_per_run": int(os.getenv("AUDITOR_MAX_ITEMS_PER_RUN") or 20),
        "request_timeout_seconds": float(
            os.getenv("AUDITOR_REQUEST_TIMEOUT_SECONDS") or DEFAULT_AI_REQUEST_TIMEOUT_SECONDS
        ),
        "retry": {
            "max_attempts": int(os.getenv("AUDITOR_MAX_ATTEMPTS") or 3),
            "backoff_seconds": float(os.getenv("AUDITOR_BACKOFF_SECONDS") or 1.0),
        },
        "telegram_bot_token": os.getenv("TELEGRAM_BOT_TOKEN") or None,
        "telegram_chat_id": os.getenv("TELEGRAM_CHAT_ID") or None,
        "telegram_message_thread_id": os.getenv("AUDITOR_TELEGRAM_MESSAGE_THREAD_ID") or None,
        "telegram_timeout_seconds": float(os.getenv("TELEGRAM_TIMEOUT_SECONDS") or 10.0),
        "worker_idle_sleep_seconds": float(os.getenv("AUDITOR_WORKER_IDLE_SLEEP_SECONDS") or 10.0),
    }
    try:
        return AuditorSettings.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"Invalid Auditor settings: {exc}") from exc
