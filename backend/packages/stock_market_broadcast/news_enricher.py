from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

from packages.x_processing.ai_client import extract_response_text, parse_openai_response_payload
from packages.x_processing.formatter import format_brief
from packages.x_processing.models import DraftBrief

from .models import AlertMember
from .theme_classifier import InstrumentKnowledge, load_instrument_knowledge


_BEIJING_TZ = timezone(timedelta(hours=8))
_DEFAULT_MODEL = "gpt-6.1-terra"
_DEFAULT_REASONING_EFFORT = "low"
_DEFAULT_TIMEOUT_SECONDS = 25.0
_MIN_NEWS_CHARS = 10
_MAX_NEWS_CHARS = 220
_MAX_SOURCES = 10

STOCK_NEWS_SCHEMA: dict[str, Any] = {
    "type": "json_schema",
    "name": "stock_news_addon",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "has_news": {"type": "boolean"},
            "news_text": {"type": "string"},
            "event_date": {"type": "string"},
            "event_scope": {"type": "string", "enum": ["company", "sector_or_macro", "none"]},
            "reason_if_empty": {"type": "string"},
        },
        "required": ["has_news", "news_text", "event_date", "event_scope", "reason_if_empty"],
    },
}

_PAREN_MARKDOWN_LINK_RE = re.compile(
    r"[（(]\s*\[[^\]\n]{1,200}\]\(https?://[^)\s]+(?:\s+\"[^\"]*\")?\)\s*[)）]",
    re.IGNORECASE,
)
_MARKDOWN_LINK_RE = re.compile(
    r"\[([^\]\n]{1,200})\]\(https?://[^)\s]+(?:\s+\"[^\"]*\")?\)",
    re.IGNORECASE,
)
_BARE_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_SPACE_RE = re.compile(r"\s+")
_FORBIDDEN_LEAD_RE = re.compile(
    r"^(?:消息面上|据消息|据悉|有报道称|有消息称|有材料提到)[，,:：\s]*",
)
_TRAILING_EMPTY_PARENS_RE = re.compile(r"[（(]\s*[)）]\s*")


@dataclass(frozen=True, slots=True)
class NewsEnrichmentResult:
    content: str
    status: str  # "enriched" | "empty" | "fallback"
    model: str | None = None
    news_text: str = ""
    event_date: str = ""
    event_scope: str = "none"
    sources: tuple[str, ...] = ()
    duration_ms: int | None = None
    reason: str | None = None

    def diagnostics(self) -> dict[str, object]:
        result: dict[str, object] = {
            "status": self.status,
            "event_scope": self.event_scope,
        }
        if self.model:
            result["model"] = self.model
        if self.news_text:
            result["news_text"] = self.news_text
        if self.event_date:
            result["event_date"] = self.event_date
        if self.sources:
            result["sources"] = list(self.sources)
        if self.duration_ms is not None:
            result["duration_ms"] = self.duration_ms
        if self.reason:
            result["reason"] = self.reason
        return result


def sanitize_news_text(raw: str) -> str:
    text = _PAREN_MARKDOWN_LINK_RE.sub("", raw or "")
    text = _MARKDOWN_LINK_RE.sub("", text)
    text = _BARE_URL_RE.sub("", text)
    text = _TRAILING_EMPTY_PARENS_RE.sub("", text)
    text = _SPACE_RE.sub(" ", text).strip()
    text = _FORBIDDEN_LEAD_RE.sub("", text).strip()
    # Clean stray spaces immediately before sentence-ending punctuation after link removal.
    text = re.sub(r"\s+([。！？；，,.!?;:])", r"\1", text)
    return text


def _extract_sources(payload: dict[str, Any]) -> tuple[str, ...]:
    sources: list[str] = []
    seen: set[str] = set()
    for item in payload.get("output", []):
        if not isinstance(item, dict):
            continue
        action = item.get("action")
        if isinstance(action, dict):
            for source in action.get("sources") or []:
                if isinstance(source, dict) and isinstance(source.get("url"), str):
                    url = source["url"].strip()
                    if url and url not in seen:
                        seen.add(url)
                        sources.append(url)
        for block in item.get("content") or []:
            if not isinstance(block, dict):
                continue
            for annotation in block.get("annotations") or []:
                if (
                    isinstance(annotation, dict)
                    and annotation.get("type") == "url_citation"
                    and isinstance(annotation.get("url"), str)
                ):
                    url = annotation["url"].strip()
                    if url and url not in seen:
                        seen.add(url)
                        sources.append(url)
    return tuple(sources[:_MAX_SOURCES])


def _default_responses_search(
    *,
    api_key: str,
    base_url: str,
    model: str,
    reasoning_effort: str,
    timeout_seconds: float,
    prompt: str,
) -> dict[str, Any]:
    base = base_url.rstrip("/")
    url = base if base.endswith("/responses") else f"{base}/responses"
    response = requests.post(
        url,
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model,
            "input": prompt,
            "tools": [{"type": "web_search"}],
            "tool_choice": "required",
            "include": ["web_search_call.action.sources"],
            "text": {"format": STOCK_NEWS_SCHEMA},
            "reasoning": {"effort": reasoning_effort},
        },
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    return parse_openai_response_payload(response)


class StockNewsEnricher:
    def __init__(
        self,
        *,
        search_fn: Callable[[str], dict[str, Any]] | None,
        model: str | None,
        knowledge: dict[str, InstrumentKnowledge] | None = None,
        reasoning_effort: str = _DEFAULT_REASONING_EFFORT,
    ) -> None:
        self.search_fn = search_fn
        self.model = model
        self.knowledge = knowledge if knowledge is not None else load_instrument_knowledge()
        self.reasoning_effort = reasoning_effort

    @classmethod
    def from_environment(cls) -> StockNewsEnricher:
        try:
            knowledge = load_instrument_knowledge()
        except Exception as exc:
            print(f"[stock-market] news enricher knowledge unavailable error={type(exc).__name__}")
            knowledge = {}

        api_key = (
            (os.getenv("STOCK_MARKET_NEWS_OPENAI_API_KEY") or "").strip()
            or (os.getenv("OPENAI_RELAY_API_KEY") or "").strip()
            or (os.getenv("OPENAI_API_KEY") or "").strip()
            or (os.getenv("ODAILY_LLM_API_KEY") or "").strip()
        )
        if not api_key:
            return cls(search_fn=None, model=None, knowledge=knowledge)

        base_url = (
            (os.getenv("STOCK_MARKET_NEWS_OPENAI_BASE_URL") or "").strip()
            or (os.getenv("OPENAI_RELAY_BASE_URL") or "").strip()
            or (os.getenv("OPENAI_BASE_URL") or "").strip()
            or "https://api.openai.com/v1"
        )
        model = (os.getenv("STOCK_MARKET_NEWS_MODEL") or "").strip() or _DEFAULT_MODEL
        effort = (os.getenv("STOCK_MARKET_NEWS_REASONING_EFFORT") or _DEFAULT_REASONING_EFFORT).strip().lower()
        if effort not in {"low", "medium", "high"}:
            effort = _DEFAULT_REASONING_EFFORT
        raw_timeout = os.getenv("STOCK_MARKET_NEWS_TIMEOUT_SECONDS")
        try:
            timeout_seconds = float(raw_timeout) if raw_timeout else _DEFAULT_TIMEOUT_SECONDS
        except ValueError:
            timeout_seconds = _DEFAULT_TIMEOUT_SECONDS
        timeout_seconds = max(3.0, min(45.0, timeout_seconds))

        def _call(prompt: str) -> dict[str, Any]:
            return _default_responses_search(
                api_key=api_key,
                base_url=base_url,
                model=model,
                reasoning_effort=effort,
                timeout_seconds=timeout_seconds,
                prompt=prompt,
            )

        return cls(
            search_fn=_call,
            model=model,
            knowledge=knowledge,
            reasoning_effort=effort,
        )

    def _build_prompt(
        self,
        *,
        symbol: str,
        profile: InstrumentKnowledge,
        now: int,
        recent_news: Sequence[dict[str, Any]] = (),
    ) -> str:
        ref_time = datetime.fromtimestamp(now, _BEIJING_TZ).strftime("%Y-%m-%d %H:%M")
        company = profile.company_name or symbol
        tags = "、".join(profile.business_tags)
        ticker_hint = f"美股代码：{symbol}"
        if profile.exchange_ticker:
            ticker_hint = f"Binance 合约代码 {symbol} 对应美股 {profile.exchange_ticker}"

        dedup_block = ""
        cleaned_recent = [
            str(item.get("news_text") or "").strip()
            for item in recent_news
            if isinstance(item, dict) and str(item.get("news_text") or "").strip()
        ]
        if cleaned_recent:
            lines = "\n".join(f"- {text}" for text in cleaned_recent[:5])
            dedup_block = (
                f"\n近 24 小时已播报过的相关新闻：\n{lines}\n"
                "不要重复播报已列出的同一事件；只有在出现明确新进展或新的重大事件时才返回 has_news=true，"
                "否则必须返回 has_news=false 且 news_text=\"\"。\n"
            )

        return (
            f"你是美股行情快讯的信息补充助手。当前参考时间（北京时间）：{ref_time}。\n"
            f"请联网搜索 {ticker_hint}（公司/产品：{company}，业务：{tags}）在参考时间前最近 72 小时内"
            "（若为仍在持续发酵的宏观或板块重大催化，可放宽至近 5 天）的重点新闻或重大事件。\n"
            f"{dedup_block}\n"
            "要求：\n"
            "1. 范围与标准：既可纳入该公司自身事件（财报、并购、融资、大额订单、司法或监管裁定、"
            "指数纳入、业务重大进展、链上或 ETF 资金流大动作等），也可纳入直接影响所属板块或底层资产的外围/宏观/行业重大动向。"
            "标准宽松，看到可信度尚可且与标的相关的重大新闻即可。\n"
            "2. 允许放空：不要拿明显过期旧闻、例行参会通知、小额 Form 144 减持或纯涨跌复盘充数。"
            "若近期没有值得播报的新闻，返回 has_news=false、news_text=\"\"、event_scope=\"none\"。\n"
            "3. 严禁归因：不要推测或声称行情“受此影响上涨/下跌”，只客观陈述最新重大新闻事实。\n"
            "4. 表达与格式：news_text 将换行直接接在行情句后。"
            "写清明确主体、具体动作和关键数据或结果；不要写“消息面上，”“据悉，”“有报道称”“有材料提到”等开场套话，"
            "不要重复涨跌幅或现价，不要包含任何 URL 或 Markdown 链接。"
            "用 1 至 2 句简洁中文，单段无换行，控制在 20 至 140 字内。\n"
            "5. 只输出符合 JSON Schema 的 JSON。"
        )

    def enrich(
        self,
        *,
        member: AlertMember,
        title: str,
        base_content: str,
        now: int,
        recent_news: Sequence[dict[str, Any]] = (),
    ) -> NewsEnrichmentResult:
        symbol = member.instrument.asset_name
        profile = self.knowledge.get(symbol)
        if profile is None or not profile.verified or not profile.business_tags:
            return NewsEnrichmentResult(
                content=base_content,
                status="fallback",
                model=self.model,
                reason="knowledge_missing",
            )
        if self.search_fn is None or self.model is None:
            return NewsEnrichmentResult(
                content=base_content,
                status="fallback",
                model=self.model,
                reason="enricher_unavailable",
            )

        prompt = self._build_prompt(
            symbol=symbol,
            profile=profile,
            now=now,
            recent_news=recent_news,
        )
        started = time.perf_counter()
        try:
            payload = self.search_fn(prompt)
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000)
            print(f"[stock-market] news enrichment fallback symbol={symbol} error={type(exc).__name__} detail={exc}")
            return NewsEnrichmentResult(
                content=base_content,
                status="fallback",
                model=self.model,
                duration_ms=duration_ms,
                reason="search_error",
            )
        duration_ms = round((time.perf_counter() - started) * 1000)

        calls = [
            item
            for item in (payload.get("output") or [])
            if isinstance(item, dict) and item.get("type") == "web_search_call"
        ]
        if not any(item.get("status") == "completed" for item in calls):
            return NewsEnrichmentResult(
                content=base_content,
                status="fallback",
                model=self.model,
                duration_ms=duration_ms,
                reason="no_web_search_call",
            )

        sources = _extract_sources(payload)
        try:
            raw_text = extract_response_text(payload)
            parsed = json.loads(raw_text)
        except (TypeError, ValueError):
            return NewsEnrichmentResult(
                content=base_content,
                status="fallback",
                model=self.model,
                sources=sources,
                duration_ms=duration_ms,
                reason="invalid_response",
            )

        if not isinstance(parsed, dict):
            return NewsEnrichmentResult(
                content=base_content,
                status="fallback",
                model=self.model,
                sources=sources,
                duration_ms=duration_ms,
                reason="invalid_response",
            )

        has_news = parsed.get("has_news")
        raw_news_text = parsed.get("news_text")
        event_date = str(parsed.get("event_date") or "").strip()[:32]
        event_scope = str(parsed.get("event_scope") or "none").strip()
        if event_scope not in {"company", "sector_or_macro", "none"}:
            event_scope = "none"
        reason_if_empty = str(parsed.get("reason_if_empty") or "").strip()[:200]

        if not isinstance(has_news, bool) or not isinstance(raw_news_text, str):
            return NewsEnrichmentResult(
                content=base_content,
                status="fallback",
                model=self.model,
                sources=sources,
                duration_ms=duration_ms,
                reason="invalid_response",
            )

        if not has_news:
            return NewsEnrichmentResult(
                content=base_content,
                status="empty",
                model=self.model,
                event_scope="none",
                sources=sources,
                duration_ms=duration_ms,
                reason=reason_if_empty or "no_news",
            )

        sanitized = sanitize_news_text(raw_news_text)
        if len(sanitized) < _MIN_NEWS_CHARS or len(sanitized) > _MAX_NEWS_CHARS:
            return NewsEnrichmentResult(
                content=base_content,
                status="fallback",
                model=self.model,
                event_date=event_date,
                event_scope=event_scope,
                sources=sources,
                duration_ms=duration_ms,
                reason="news_length_invalid",
            )

        combined = f"{base_content}\n{sanitized}"
        try:
            formatted = format_brief(DraftBrief(title=title, content=combined))
        except Exception as exc:
            print(f"[stock-market] news format validation failed symbol={symbol} error={type(exc).__name__} detail={exc}")
            return NewsEnrichmentResult(
                content=base_content,
                status="fallback",
                model=self.model,
                event_date=event_date,
                event_scope=event_scope,
                sources=sources,
                duration_ms=duration_ms,
                reason="format_validation_failed",
            )

        return NewsEnrichmentResult(
            content=formatted.content,
            status="enriched",
            model=self.model,
            news_text=sanitized,
            event_date=event_date,
            event_scope=event_scope if event_scope != "none" else "company",
            sources=sources,
            duration_ms=duration_ms,
        )
