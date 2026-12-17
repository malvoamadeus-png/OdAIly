"""Account-level content quality audit for low-efficiency X Agent accounts."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Callable

from .analysis import (
    XAgentAnalyzer,
    XAgentModelFailure,
    _message_content,
    _parse_json_object,
    _retryable,
)
from .module_control import module_active


ACCOUNT_AUDIT_PROMPT_VERSION = "x_agent_account_audit_v2"
ACCOUNT_AUDIT_MIN_CONTENT_COUNT = 10
ACCOUNT_AUDIT_MAX_RATIO_PERCENT = 6
ACCOUNT_AUDIT_MIN_HOT_TOPICS = 16
ACCOUNT_AUDIT_SAMPLE_MIN_POSTS = 5
ACCOUNT_AUDIT_SAMPLE_MAX_POSTS = 20
ACCOUNT_AUDIT_INTERVAL = timedelta(days=7)
ACCOUNT_AUDIT_RETRY_COOLDOWN = timedelta(hours=1)
ACCOUNT_AUDIT_DISMISS_COOLDOWN = timedelta(days=30)
ACCOUNT_AUDIT_WORKERS = 6

AUDIT_MODULES = (
    "hot_topic",
    "investment_leads",
    "project_promotion",
    "market_sentiment",
)
MODULE_TO_SUBSCRIPTION_COLUMN = {
    "hot_topic": "hot_topic_enabled",
    "investment_leads": "investment_leads_enabled",
    "project_promotion": "project_promotion_enabled",
    "market_sentiment": "market_sentiment_enabled",
}
VALID_RECOMMENDATIONS = {
    "disable_modules",
    "switch_modules",
    "keep",
    "insufficient_data",
    "failed",
}
VALID_REVIEW_SCOPES = {"", "none", "bottom_decile", "low_efficiency_pool"}
VALID_AUDIT_FILTERS = {
    "all",
    "actionable",
    "disable_modules",
    "switch_modules",
    "keep",
    "insufficient_data",
    "dismissed",
    "unaudited",
}


def low_efficiency_pool_sql(alias: str) -> str:
    posts = f"{alias}.cumulative_content_count"
    hits = f"{alias}.cumulative_hot_topic_count"
    scaled_hits = f"(CAST({hits} AS bigint) * 100)"
    rate = ACCOUNT_AUDIT_MAX_RATIO_PERCENT
    minimum = ACCOUNT_AUDIT_MIN_HOT_TOPICS
    return (
        f"{alias}.status='followed' AND {alias}.hot_topic_enabled=true "
        f"AND {posts} >= {ACCOUNT_AUDIT_MIN_CONTENT_COUNT} AND ("
        f"({scaled_hits} < {rate} * CAST({posts} AS bigint) AND ("
        f"{hits} BETWEEN {minimum} AND {minimum + 1} "
        f"OR ({hits} < {minimum} AND {alias}.market_sentiment_enabled=true))) "
        f"OR ({hits} < {minimum} AND {scaled_hits} >= {rate} * CAST({posts} AS bigint) "
        f"AND {scaled_hits} < {rate + 2} * CAST({posts} AS bigint)))"
    )


def audit_filter_sql_clause(audit_filter: str, *, alias: str = "au") -> str:
    """Return a validated SQL predicate for x_agent_account_audits filtering."""
    if audit_filter not in VALID_AUDIT_FILTERS:
        raise ValueError("不支持的体检推荐筛选")
    if audit_filter == "all":
        return ""
    if audit_filter == "actionable":
        return (
            f"{alias}.recommendation IN ('disable_modules','switch_modules') "
            f"AND COALESCE({alias}.human_decision,'pending')='pending'"
        )
    if audit_filter == "disable_modules":
        return f"{alias}.recommendation='disable_modules' AND COALESCE({alias}.human_decision,'pending')<>'dismissed'"
    if audit_filter == "switch_modules":
        return f"{alias}.recommendation='switch_modules' AND COALESCE({alias}.human_decision,'pending')<>'dismissed'"
    if audit_filter == "keep":
        return f"{alias}.recommendation='keep'"
    if audit_filter == "insufficient_data":
        return f"{alias}.recommendation='insufficient_data'"
    if audit_filter == "dismissed":
        return f"{alias}.human_decision='dismissed'"
    return f"({alias}.screen_name_lower IS NULL OR {alias}.recommendation='failed')"


def extract_raw_samples_from_sources(
    *,
    inbox_rows: list[dict[str, Any]],
    content_rows: list[dict[str, Any]],
    material_rows: list[dict[str, Any]],
    limit: int = ACCOUNT_AUDIT_SAMPLE_MAX_POSTS,
) -> list[dict[str, Any]]:
    """Combine stored post rows across inbox, content_items, and investment materials."""
    raw_items: list[dict[str, Any]] = []
    for row in inbox_rows:
        payload = _decode_json(row.get("payload_json"), {})
        if not isinstance(payload, dict):
            continue
        raw_items.append({
            "tweet_id": str(row.get("tweet_id") or payload.get("tweet_id") or ""),
            "created_at": payload.get("created_at_iso") or row.get("collected_at"),
            "activity_type": payload.get("activity_type") or "original",
            "author_text": payload.get("text") or payload.get("expanded_text") or "",
            "quoted_text": payload.get("quote_text") or "",
            "url": payload.get("url") or "",
            "priority": 3,
        })
    for row in content_rows:
        refs = _decode_json(row.get("references_json"), {})
        quoted_text = refs.get("quote_text") if isinstance(refs, dict) else ""
        raw_items.append({
            "tweet_id": str(row.get("tweet_id") or ""),
            "created_at": row.get("created_at"),
            "activity_type": row.get("activity_type") or "original",
            "author_text": row.get("content_text") or row.get("expanded_text") or "",
            "quoted_text": quoted_text or "",
            "url": row.get("source_url") or "",
            "priority": 2,
        })
    for row in material_rows:
        payload = _decode_json(row.get("payload_json"), {})
        if not isinstance(payload, dict):
            continue
        relation = str(row.get("relation") or payload.get("relation") or "original")
        text = str(payload.get("text") or "")
        if relation == "repost" and text:
            author = str(payload.get("author_screen_name") or "").strip()
            author_text = f"[纯转发 @{author}] {text}" if author else f"[纯转发] {text}"
        else:
            author_text = text
        quoted_text = ""
        related = payload.get("related_materials")
        if isinstance(related, list):
            for rel in related:
                if isinstance(rel, dict) and rel.get("role") == "quoted_post" and rel.get("text"):
                    rel_author = str(rel.get("author_screen_name") or "").strip()
                    quoted_text = f"@{rel_author}: {rel.get('text')}" if rel_author else str(rel.get("text"))
                    break
        raw_items.append({
            "tweet_id": str(row.get("material_id") or payload.get("material_id") or ""),
            "created_at": row.get("activity_at") or row.get("posted_at") or payload.get("created_at_iso") or row.get("last_observed_at"),
            "activity_type": relation,
            "author_text": author_text,
            "quoted_text": quoted_text,
            "url": payload.get("url") or "",
            "priority": 1,
        })
    return build_account_post_samples(raw_items, limit=limit)


@dataclass(frozen=True)
class AccountAuditVerdict:
    recommendation: str
    style_label: str
    reason: str
    module_recommendations: dict[str, str]
    evidence_posts: list[dict[str, Any]]
    actual_model: str
    fallback_reason: str | None


def _iso_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        dt = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        return dt.isoformat()
    return str(value).strip()


def _decode_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return default


def _compact(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split()).strip()
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


def build_account_post_samples(
    raw_items: list[dict[str, Any]],
    *,
    limit: int = ACCOUNT_AUDIT_SAMPLE_MAX_POSTS,
) -> list[dict[str, Any]]:
    """Normalize and deduplicate stored posts for an account, newest first."""
    by_key: dict[str, dict[str, Any]] = {}
    for item in raw_items:
        tweet_id = str(item.get("tweet_id") or "").strip()
        created_at = _iso_text(item.get("created_at"))
        activity_type = str(item.get("activity_type") or "original").strip().lower()
        if activity_type not in {"original", "quote", "reply", "repost"}:
            activity_type = "original"
        author_text = _compact(item.get("author_text"), 360)
        quoted_text = _compact(item.get("quoted_text"), 180)
        url = str(item.get("url") or "").strip()
        if not author_text and not quoted_text:
            continue
        key = tweet_id or f"{created_at}:{author_text[:80]}"
        priority = int(item.get("priority") or 0)
        existing = by_key.get(key)
        candidate = {
            "tweetId": tweet_id,
            "createdAt": created_at,
            "activityType": activity_type,
            "authorText": author_text,
            "quotedText": quoted_text,
            "url": url,
            "_priority": priority,
        }
        if existing is None or priority > existing["_priority"] or (
            priority == existing["_priority"] and len(author_text) > len(existing["authorText"])
        ):
            by_key[key] = candidate
    ordered = sorted(
        by_key.values(),
        key=lambda row: (row["createdAt"], row["tweetId"]),
        reverse=True,
    )
    result: list[dict[str, Any]] = []
    for row in ordered[: max(1, limit)]:
        row.pop("_priority", None)
        result.append(row)
    return result


def subscription_patch_from_audit(
    current_switches: dict[str, bool],
    module_recommendations: dict[str, Any],
) -> dict[str, bool]:
    """Convert normalized module recommendations into a subscription patch."""
    patch: dict[str, bool] = {}
    for module, column in MODULE_TO_SUBSCRIPTION_COLUMN.items():
        if not module_active(module):
            continue
        action = str(module_recommendations.get(module) or "keep").strip().lower()
        current = bool(current_switches.get(column))
        if action == "disable" and current:
            patch[column] = False
        elif action == "enable" and not current:
            patch[column] = True
    return patch


def audit_payload_from_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    modules_raw = _decode_json(row.get("module_recommendations_json"), {})
    if not isinstance(modules_raw, dict):
        modules_raw = {}
    evidence_raw = _decode_json(row.get("evidence_posts_json"), [])
    if not isinstance(evidence_raw, list):
        evidence_raw = []
    return {
        "status": str(row.get("status") or "succeeded"),
        "recommendation": str(row.get("recommendation") or "keep"),
        "styleLabel": str(row.get("style_label") or ""),
        "reason": str(row.get("reason") or ""),
        "moduleRecommendations": {
            module: str(modules_raw.get(module) or "keep")
            for module in AUDIT_MODULES
        },
        "evidencePosts": [item for item in evidence_raw[:3] if isinstance(item, dict)],
        "sampleCount": int(row.get("sample_count") or 0),
        "snapshotContentCount": int(row.get("snapshot_content_count") or 0),
        "snapshotHotTopicCount": int(row.get("snapshot_hot_topic_count") or 0),
        "snapshotLeadCount": int(row.get("snapshot_lead_count") or 0),
        "promptVersion": str(row.get("prompt_version") or ""),
        "actualModel": str(row.get("actual_model") or ""),
        "fallbackReason": row.get("fallback_reason"),
        "lastError": row.get("last_error"),
        "humanDecision": str(row.get("human_decision") or "pending"),
        "humanDecidedAt": _iso_text(row.get("human_decided_at")) or None,
        "humanDecidedBy": str(row.get("human_decided_by") or ""),
        "auditedAt": _iso_text(row.get("audited_at")) or None,
    }


def audit_run_payload_from_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "runId": str(row.get("run_id") or ""),
        "triggerKind": str(row.get("trigger_kind") or "manual"),
        "status": str(row.get("status") or "queued"),
        "force": bool(row.get("force")),
        "candidateCount": int(row.get("candidate_count") or 0),
        "processedCount": int(row.get("processed_count") or 0),
        "succeededCount": int(row.get("succeeded_count") or 0),
        "failedCount": int(row.get("failed_count") or 0),
        "disableCount": int(row.get("disable_count") or 0),
        "switchCount": int(row.get("switch_count") or 0),
        "keepCount": int(row.get("keep_count") or 0),
        "insufficientCount": int(row.get("insufficient_count") or 0),
        "requestedBy": str(row.get("requested_by") or ""),
        "error": row.get("error"),
        "startedAt": _iso_text(row.get("started_at")) or None,
        "completedAt": _iso_text(row.get("completed_at")) or None,
        "updatedAt": _iso_text(row.get("updated_at")) or None,
    }


class XAgentAccountAuditor:
    """OpenAI-compatible classifier advising per-module subscriptions for low-yield X accounts."""

    def __init__(
        self,
        *,
        primary_model: str | None = None,
        fallback_model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float = 45.0,
        max_attempts: int = 2,
        post_json: Callable[[str, str, bytes, float], dict[str, Any]] | None = None,
    ) -> None:
        self.primary_model = (
            primary_model
            or os.getenv("X_AGENT_ACCOUNT_AUDIT_MODEL")
            or os.getenv("X_AGENT_MODEL")
            or os.getenv("HOTTOPIC_MODEL")
            or "gpt-6-luna"
        )
        self.fallback_model = (
            fallback_model
            or os.getenv("X_AGENT_ACCOUNT_AUDIT_FALLBACK_MODEL")
            or os.getenv("X_AGENT_FALLBACK_MODEL")
            or os.getenv("HOTTOPIC_FALLBACK_MODEL")
            or "gpt-6-luna"
        )
        self.base_url = (
            base_url
            or os.getenv("X_AGENT_ACCOUNT_AUDIT_BASE_URL")
            or os.getenv("X_AGENT_OPENAI_BASE_URL")
            or os.getenv("HOTTOPIC_OPENAI_BASE_URL")
            or os.getenv("ODAILY_LLM_BASE_URL")
            or os.getenv("OPENAI_BASE_URL")
            or ""
        ).rstrip("/")
        self.api_key = (
            api_key
            or os.getenv("X_AGENT_ACCOUNT_AUDIT_API_KEY")
            or os.getenv("HOTTOPIC_OPENAI_API_KEY")
            or XAgentAnalyzer._default_api_key(self.base_url)
        )
        self.timeout = timeout
        self.max_attempts = max(1, max_attempts)
        self._post_json = post_json or XAgentAnalyzer._http_post_json
        if not self.base_url or not self.api_key:
            raise RuntimeError("X Agent account auditor requires a compatible model base URL and API key")

    def audit(
        self,
        account_context: dict[str, Any],
        samples: list[dict[str, Any]],
    ) -> AccountAuditVerdict:
        prompt = self._prompt(account_context, samples)
        primary_error: str | None = None
        try:
            parsed = self._request(self.primary_model, prompt)
            return self._normalize_verdict(
                parsed,
                account_context=account_context,
                samples=samples,
                actual_model=self.primary_model,
                fallback_reason=None,
            )
        except Exception as exc:
            primary_error = f"{type(exc).__name__}: {exc}"
        if not self.fallback_model or self.fallback_model == self.primary_model:
            raise XAgentModelFailure(primary_error or "primary model failed")
        try:
            parsed = self._request(self.fallback_model, prompt)
            return self._normalize_verdict(
                parsed,
                account_context=account_context,
                samples=samples,
                actual_model=self.fallback_model,
                fallback_reason=primary_error,
            )
        except Exception as exc:
            raise XAgentModelFailure(f"primary={primary_error}; fallback={type(exc).__name__}: {exc}") from exc

    def _request(self, model: str, prompt: str) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.1,
        }
        lowered = model.lower()
        if lowered.startswith("gpt-"):
            body["reasoning_effort"] = "none"
        elif lowered.startswith(("deepseek-", "odaily-deepseek-")):
            body["thinking"] = {"type": "disabled"}
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        last_error: Exception | None = None
        for attempt in range(self.max_attempts):
            try:
                raw = self._post_json(self.base_url, self.api_key, payload, self.timeout)
                content = _message_content(raw)
                return _parse_json_object(content)
            except Exception as exc:
                last_error = exc
                if attempt + 1 < self.max_attempts and _retryable(exc):
                    time.sleep(min(4.0, 0.75 * (2**attempt)))
                    continue
                break
        assert last_error is not None
        raise last_error

    @staticmethod
    def _prompt(account_context: dict[str, Any], samples: list[dict[str, Any]]) -> str:
        compact_samples = [
            {
                "tweet_id": item["tweetId"],
                "created_at": item["createdAt"],
                "activity_type": item["activityType"],
                "author_text": item["authorText"],
                **({"quoted_text": item["quotedText"]} if item.get("quotedText") else {}),
            }
            for item in samples[:ACCOUNT_AUDIT_SAMPLE_MAX_POSTS]
        ]
        input_payload = {
            "account": {
                "screen_name": account_context.get("screen_name"),
                "display_name": account_context.get("display_name") or "",
                "current_switches": account_context.get("current_switches") or {},
                "stats": account_context.get("stats") or {},
            },
            "recent_posts": compact_samples,
        }
        schema_example = {
            "style_label": "Meme口水/梗图转发",
            "reason": "近期发言以 Meme 口号、梗图互动和简短引用为主，缺乏群体热点议题与边际新闻变化，建议关闭热点话题与投资线索。",
            "module_actions": {
                "hot_topic": "disable",
                "investment_leads": "disable",
                "project_promotion": "keep",
                "market_sentiment": "keep",
            },
            "evidence_tweet_ids": ["1234567890", "1234567891"],
        }
        return (
            "你是 OdAIly X Agent 的账号内容质量审核员。当前账号接近热点订阅的 16 个热点或 6% 包含率保留门槛，"
            "或因订阅市场情绪而保留。重点判断作者平时是否报道、转述或解读多起独立事件。"
            "请结合账号历史统计与最近最多 20 条发言，判断每个模块的订阅建议（仅给推荐，不直接改配置）。\n\n"
            "四个模块定义：\n"
            "1. hot_topic（热点话题）：关注行业公共事件、大项目进展、政策、安全事件或引发群体广泛讨论的议题；"
            "个人日常口水、Meme 刷屏喊单、梗图转发、单纯复读均不算。\n"
            "2. investment_leads（投资线索）：关注公司、行业、市场或协议层面的边际变化新闻、重大催化、具名核心主体反常动作"
            "或可延伸出具体资产逻辑的新增事实；纯 Meme 玩梗、情绪喊单、无实质信息增量的个人吐槽均不算。\n"
            "3. project_promotion（按头操作）：包括直接推介（明确看多或建议关注/买入某个具体项目/代币并说明理由）"
            "与操作建议（给出具体可执行路径及明确获利来源，如空投、撸毛、刷分、套利、CA 玩法、具体项目测算等）。\n"
            "4. market_sentiment（市场情绪）：对大盘、BTC/ETH/主流 CEX 币或美股/指数/ETF 给出明确的看多/看空/谨慎/狂热态度判断"
            "（链上土狗/Meme 喊单不算）。\n\n"
            "判定规则：\n"
            f"- 暂停模块：{', '.join(module for module in AUDIT_MODULES if not module_active(module)) or '无'}。暂停模块一律返回 keep。\n"
            "- 必须重点看 author_text 与转发/引用习惯，不能把 quoted_text 里原作者的高质量分析误算作本账号自己的输出"
            "（例如本账号只写 'Good take.' / '牛逼' / emoji 引用别人）。\n"
            "- 每个模块只能输出 'disable'（建议关闭）、'enable'（建议开启）或 'keep'（维持现状）。\n"
            "- 若账号主要是 Meme 梗图/喊单/口水/刷屏/无效日常，对任何模块都无稳定价值：将已开启的模块标为 'disable'（尤其是 hot_topic 与 investment_leads），未开启的标为 'keep'。\n"
            "- 若账号很少参与大事件也不产边际新闻，但经常讲具体项目玩法、CA、撸毛攻略或收益路径：通常建议 hot_topic='disable'、investment_leads='disable'、project_promotion='enable'（若已开启则 'keep'）。\n"
            "- 若账号专注输出主流大盘/BTC/美股明确多空观点而不产热点与新闻线索：可建议 hot_topic='disable'、investment_leads='disable'、market_sentiment='enable'。\n"
            "- 若近期发言确有真实行业新闻、一手披露或深度研究价值，只是暂未撞上热点：对应有价值的模块保持 'keep'。\n"
            "- 只返回合法 JSON，不要 markdown 或额外解释。格式示例："
            f"{json.dumps(schema_example, ensure_ascii=False)}\n"
            f"输入数据：{json.dumps(input_payload, ensure_ascii=False)}"
        )

    @staticmethod
    def _normalize_verdict(
        parsed: dict[str, Any],
        *,
        account_context: dict[str, Any],
        samples: list[dict[str, Any]],
        actual_model: str,
        fallback_reason: str | None,
    ) -> AccountAuditVerdict:
        style_label = _compact(parsed.get("style_label") or "待分类", 40) or "待分类"
        reason = _compact(parsed.get("reason") or "", 180)
        if not reason:
            raise ValueError("account audit response missing reason")

        current_switches = account_context.get("current_switches") or {}
        raw_actions = parsed.get("module_actions")
        if not isinstance(raw_actions, dict):
            raise ValueError("account audit response missing module_actions")

        normalized_actions: dict[str, str] = {}
        for module in AUDIT_MODULES:
            if not module_active(module):
                normalized_actions[module] = "keep"
                continue
            raw_action = str(raw_actions.get(module) or "keep").strip().lower()
            if raw_action not in {"disable", "enable", "keep"}:
                raw_action = "keep"
            column = MODULE_TO_SUBSCRIPTION_COLUMN[module]
            is_enabled = bool(current_switches.get(column))
            if raw_action == "enable" and is_enabled:
                normalized_actions[module] = "keep"
            elif raw_action == "disable" and not is_enabled:
                normalized_actions[module] = "keep"
            else:
                normalized_actions[module] = raw_action

        has_enable = any(normalized_actions[module] == "enable" for module in AUDIT_MODULES)
        has_disable = any(normalized_actions[module] == "disable" for module in AUDIT_MODULES)
        if has_enable:
            recommendation = "switch_modules"
        elif has_disable:
            recommendation = "disable_modules"
        else:
            recommendation = "keep"

        sample_by_id = {item["tweetId"]: item for item in samples if item.get("tweetId")}
        raw_ids = parsed.get("evidence_tweet_ids")
        evidence_posts: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        if isinstance(raw_ids, list):
            for value in raw_ids:
                tid = str(value or "").strip()
                if tid and tid in sample_by_id and tid not in seen_ids:
                    seen_ids.add(tid)
                    evidence_posts.append(sample_by_id[tid])
                if len(evidence_posts) >= 3:
                    break
        if not evidence_posts:
            evidence_posts = list(samples[:2])

        return AccountAuditVerdict(
            recommendation=recommendation,
            style_label=style_label,
            reason=reason,
            module_recommendations=normalized_actions,
            evidence_posts=evidence_posts,
            actual_model=actual_model,
            fallback_reason=fallback_reason,
        )
