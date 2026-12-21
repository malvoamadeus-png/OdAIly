from __future__ import annotations

import math
import os
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from packages.common.paths import ensure_runtime_dirs, get_paths
from packages.editor_plugin_local_store import LocalEditorPluginStore
from packages.common.storage import load_storage_settings


def _now() -> datetime:
    return datetime.now(UTC)


def _source_label(source: str) -> str:
    return {
        "x": "X",
        "telegram_channel": "Telegram",
        "non_mainstream_media": "Crypto信源",
        "ai_source": "AI信源",
        "external_media_alert": "Crypto信源",
        "ai_source_alert": "AI信源",
        "blockbeats": "BlockBeats",
        "panews": "PANews",
        "jinse": "金色财经",
        "jin10": "金十",
        "hyperliquid_news": "Hyperliquid监测",
    }.get(source, source)


def _news_type_label(news_type: str | None) -> str:
    return {
        "onchain": "链上",
        "funding": "融资",
        "non_mainstream_media": "Crypto信源",
        "ai_source": "AI信源",
        "mainstream_media": "Crypto信源",
    }.get(news_type or "", "常规")


def _format_equity_jury_score(heat: Any) -> int | None:
    if heat is None or isinstance(heat, bool):
        return None
    try:
        value = float(heat)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    if value < 0.0:
        return 0
    if value <= 1.0:
        return int(round(value * 100.0))
    return int(round(min(100.0, value)))


def _odaily_newsflash_url(source_item_id: str | None, fallback: str | None) -> str | None:
    if source_item_id and str(source_item_id).isdigit():
        return f"https://www.odaily.news/zh-CN/newsflash/{source_item_id}"
    return fallback


def _auto_newsflash_console_url(event_id: str) -> str | None:
    base_url = (os.getenv("EDITOR_PLUGIN_CONSOLE_URL") or "").strip().rstrip("/")
    if not base_url:
        return None
    parsed = urlsplit(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    query = parse_qsl(parsed.query, keep_blank_values=True)
    query.extend((
        ("view", "x_agent"),
        ("x_agent_tab", "auto_newsflash"),
        ("event_id", event_id),
    ))
    # Drop any old hash route such as /#tasks; the console reads these
    # parameters from the URL query before rendering its initial view.
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", urlencode(query), ""))


class LocalEditorPluginFeedWriter:
    def __init__(self, store: LocalEditorPluginStore | None = None) -> None:
        if store is None and load_storage_settings().backend == "postgres":
            from packages.editor_plugin_postgres_local_store import PostgresEditorPluginLocalStore

            store = PostgresEditorPluginLocalStore()
        if store is None:
            paths = get_paths()
            ensure_runtime_dirs(paths)
            store = LocalEditorPluginStore(paths.runtime_dir / "editor_plugin_local.sqlite")
        self.store = store

    def upsert_telegram_aggregate(
        self, *, channel: str, message_id: int, content: str, source_url: str,
        occurred_at: datetime | None = None,
    ) -> None:
        from packages.telegram_channel_format import format_aggregated_message

        text = format_aggregated_message(channel, content)
        if not text:
            return
        self.store.upsert_feed_items([{
            "feed_item_id": f"{channel.casefold()}:{message_id}",
            "feed_kind": "telegram_aggregate",
            "lane": "high",
            "priority": 88,
            "title": text,
            "summary": "",
            "badges": [{"label": "来源", "value": channel, "tone": "neutral"}],
            "status_label": "聚合新闻",
            "status_tone": "neutral",
            "occurred_at": occurred_at or _now(),
            "source_url": source_url,
            "detail_url": source_url,
            "action_schema": {"type": "open_url", "url": source_url},
            "meta_json": {"source": "telegram", "channel": channel, "message_id": message_id},
        }])

    def upsert_business_news_notice(
        self,
        *,
        inbox_id: int,
        customer_name: str,
        occurred_at: datetime | None = None,
    ) -> None:
        name = str(customer_name or "商务").strip() or "商务"
        self.store.upsert_feed_items(
            [
                {
                    "feed_item_id": f"business_news:{inbox_id}",
                    "feed_kind": "business_news",
                    "lane": "high",
                    "priority": 90,
                    "title": f"{name}商务有新消息",
                    "summary": "",
                    "badges": [],
                    "status_label": None,
                    "status_tone": None,
                    "occurred_at": occurred_at or _now(),
                    "source_url": None,
                    "detail_url": None,
                    "action_schema": {"type": "read"},
                    "meta_json": {"inbox_id": inbox_id, "customer_name": name},
                }
            ]
        )

    def upsert_auto_newsflash_event(
        self,
        *,
        event_id: str,
        title: str,
        occurred_at: datetime | None = None,
    ) -> None:
        """Publish the one-time operator reminder for a newly tracked event."""
        clean_event_id = str(event_id or "").strip()
        clean_title = str(title or "").strip() or "未命名热点"
        console_url = _auto_newsflash_console_url(clean_event_id)
        self.store.upsert_feed_items(
            [
                {
                    "feed_item_id": clean_event_id,
                    "feed_kind": "auto_newsflash_event",
                    "lane": "high",
                    "priority": 96,
                    "title": f"热点自动快讯新增：{clean_title}",
                    "summary": "AI 已将该热点加入自动追踪，后续可能自动生成快讯；如不合适，请进入后台删除。",
                    "badges": [
                        {"label": "类型", "value": "热点自动快讯", "tone": "accent"},
                        {"label": "处理", "value": "请人工确认", "tone": "warning"},
                    ],
                    "status_label": "自动追踪",
                    "status_tone": "warning",
                    "occurred_at": occurred_at or _now(),
                    "source_url": console_url,
                    "detail_url": console_url,
                    "action_schema": {
                        "type": "open_url",
                        "label": "进入后台",
                        "url": console_url,
                    },
                    "meta_json": {
                        "event_id": clean_event_id,
                        "event_title": clean_title,
                        "console_url": console_url,
                    },
                }
            ]
        )

    def upsert_newsflash(
        self,
        *,
        task_id: int,
        source: str,
        source_url: str | None,
        title: str | None,
        content: str,
        status: str,
        source_item_id: str | None = None,
        news_type: str | None = None,
        publisher_decision: str | None = None,
        publisher_reason_code: str | None = None,
        publisher_category: str | None = None,
        x_account_is_ai_source: bool = False,
        feature_mode_enabled: bool = False,
        equity_jury_heat: float | int | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        lane = "ai" if source == "ai_source" or x_account_is_ai_source else "high"
        equity_jury_score = _format_equity_jury_score(equity_jury_heat)
        badges: list[dict[str, Any] | None] = [
            {"label": "来源", "value": _source_label(source), "tone": "neutral"},
            {"label": "领域", "value": _news_type_label(news_type), "tone": "neutral"} if news_type else None,
            {"label": "模式", "value": "特色", "tone": "accent"} if feature_mode_enabled else None,
            {"label": "美股评审团", "value": f"美股：{equity_jury_score}", "tone": "accent"} if equity_jury_score is not None else None,
        ]
        detail_url = source_url
        if source == 'hyperliquid_news':
            base = (os.getenv('EDITOR_PLUGIN_CONSOLE_URL') or '').strip()
            parsed = urlsplit(base)
            if parsed.scheme in {'http', 'https'} and parsed.netloc:
                detail_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path or '/',
                    urlencode({'view': 'hyperliquid_news', 'event_key': source_item_id or ''}), ''))
        self.store.upsert_feed_items(
            [
                {
                    "feed_item_id": f"newsflash:{task_id}",
                    "feed_kind": "newsflash",
                    "lane": lane,
                    "priority": 92 if status == "ready_review" else 88,
                    "title": title or "未命名快讯",
                    "summary": content,
                    "badges": [item for item in badges if item],
                    "status_label": "挂后台" if status == "ready_review" else "已直发",
                    "status_tone": "manual" if status == "ready_review" else "success",
                    "occurred_at": occurred_at or _now(),
                    "source_url": source_url,
                    "detail_url": detail_url,
                    "action_schema": {"type": "read"},
                    "meta_json": {
                        "task_id": task_id,
                        "odaily_delivery_key": f"odaily-task-{task_id}",
                        "source": source,
                        "task_status": status,
                        "publisher_decision": publisher_decision,
                        "publisher_reason_code": publisher_reason_code,
                        "publisher_category": publisher_category,
                        "news_type": news_type,
                        "x_account_is_ai_source": x_account_is_ai_source,
                        "feature_mode_enabled": feature_mode_enabled,
                        **({"equity_jury_score": equity_jury_score} if equity_jury_score is not None else {}),
                        "source_item_id": source_item_id,
                    },
                }
            ]
        )

    def upsert_external_media_alert(
        self,
        *,
        task_id: int,
        source: str,
        source_url: str | None,
        title: str | None,
        content: str,
        metadata: dict[str, Any],
        occurred_at: datetime | None = None,
    ) -> None:
        site = str(metadata.get("site_display_name") or "").strip() or _source_label(source)
        category_labels = {
            "crypto": "Crypto",
            "trump": "特朗普",
            "ai": "AI",
        }
        bloomberg_categories = metadata.get("bloomberg_categories")
        topic_badge = None
        if metadata.get("site_key") == "bloomberg_news" and isinstance(bloomberg_categories, list):
            labels = [category_labels[item] for item in bloomberg_categories if item in category_labels]
            if labels:
                topic_badge = {"label": "主题", "value": " / ".join(labels), "tone": "accent"}
        badges = [
            {"label": "来源", "value": site, "tone": "neutral"},
            {"label": "类型", "value": "标题提醒", "tone": "accent"},
        ]
        if topic_badge:
            badges.append(topic_badge)
        details = {
            "task_id": task_id,
            "source": source,
            "task_status": "notified",
            "site_key": metadata.get("site_key"),
            "pipeline_mode": metadata.get("pipeline_mode"),
            "discovery_mode": metadata.get("discovery_mode"),
        }
        if metadata.get("site_key") == "bloomberg_news":
            details["bloomberg_categories"] = bloomberg_categories
        self.store.upsert_feed_items(
            [
                {
                    "feed_item_id": f"external_media_alert:{task_id}",
                    "feed_kind": "external_media_alert",
                    "lane": "high",
                    "priority": 86,
                    "title": title or content or "Crypto信源标题提醒",
                    "summary": content or title or "Crypto信源标题提醒暂无摘要",
                    "badges": badges,
                    "status_label": "标题提醒",
                    "status_tone": "warning",
                    "occurred_at": occurred_at or _now(),
                    "source_url": source_url,
                    "detail_url": source_url,
                    "action_schema": {"type": "read"},
                    "meta_json": details,
                }
            ]
        )

    def upsert_auditor_alert(
        self,
        *,
        check_id: int,
        source_item_id: str,
        source_url: str | None,
        title: str | None,
        telegram_text: str,
        audit_result: dict[str, Any],
        occurred_at: datetime | None = None,
    ) -> None:
        self.store.upsert_feed_items(
            [
                {
                    "feed_item_id": f"auditor:{check_id}",
                    "feed_kind": "auditor_alert",
                    "lane": "high",
                    "priority": 100,
                    "title": title or "文本审查者提醒",
                    "summary": telegram_text or str(audit_result.get("summary") or "文本审查者发现疑似文本问题"),
                    "badges": [],
                    "status_label": "文本审查者",
                    "status_tone": "warning",
                    "occurred_at": occurred_at or _now(),
                    "source_url": source_url,
                    "detail_url": _odaily_newsflash_url(source_item_id, source_url),
                    "action_schema": {"type": "feedback", "actions": ["accept", "reject"]},
                    "meta_json": {
                        "source_item_id": source_item_id,
                        "severity": audit_result.get("severity"),
                        "issues": audit_result.get("issues") or [],
                        "audit_summary": audit_result.get("summary"),
                    },
                }
            ]
        )

    def upsert_fact_auditor_alert(
        self,
        *,
        check_id: int,
        source_item_id: str,
        source_url: str | None,
        title: str | None,
        summary: str,
        audit_result: dict[str, Any],
        occurred_at: datetime | None = None,
    ) -> None:
        self.store.upsert_feed_items(
            [
                {
                    "feed_item_id": f"fact_auditor:{check_id}",
                    "feed_kind": "auditor_alert",
                    "lane": "high",
                    "priority": 100,
                    "title": title or "事实审查者提醒",
                    "summary": summary or "事实审查者发现疑点",
                    "badges": [],
                    "status_label": "事实审查者",
                    "status_tone": "warning",
                    "occurred_at": occurred_at or _now(),
                    "source_url": source_url,
                    "detail_url": _odaily_newsflash_url(source_item_id, source_url),
                    "action_schema": {"type": "feedback", "actions": ["accept", "reject"]},
                    "meta_json": {
                        "source_item_id": source_item_id,
                        "check_id": check_id,
                        "fact_status": audit_result.get("status"),
                    },
                }
            ]
        )

    def upsert_writer3_context(
        self,
        *,
        context_id: int,
        current_source: str,
        current_source_item_id: str,
        current_source_url: str | None,
        current_title: str | None,
        current_content: str,
        context_text: str,
        evidence_source_item_ids: list[str],
        occurred_at: datetime | None = None,
    ) -> None:
        if current_content and context_text:
            summary = f"原文：{current_content}\n\n此前消息：{context_text}"
        elif current_content:
            summary = f"原文：{current_content}"
        elif context_text:
            summary = f"此前消息：{context_text}"
        else:
            summary = "此前消息暂无摘要"
        self.store.upsert_feed_items(
            [
                {
                    "feed_item_id": f"writer3:{context_id}",
                    "feed_kind": "writer3_context",
                    "lane": "low",
                    "priority": 64,
                    "title": current_title or "此前消息",
                    "summary": summary,
                    "badges": [],
                    "status_label": "此前消息",
                    "status_tone": "info",
                    "occurred_at": occurred_at or _now(),
                    "source_url": current_source_url,
                    "detail_url": _odaily_newsflash_url(current_source_item_id, current_source_url),
                    "action_schema": {"type": "feedback", "actions": ["accept", "reject"]},
                    "meta_json": {
                        "context_id": context_id,
                        "current_source": current_source,
                        "current_source_item_id": current_source_item_id,
                        "evidence_source_item_ids": evidence_source_item_ids,
                    },
                }
            ]
        )

    def upsert_whale_onchain(
        self,
        *,
        feed_item_id: str,
        address: str,
        address_label: str,
        chain_key: str,
        activity_type: str,
        direction: str | None,
        summary: str,
        tx_url: str | None,
        occurred_at: datetime | None = None,
    ) -> None:
        self.store.upsert_feed_items(
            [
                {
                    "feed_item_id": feed_item_id,
                    "feed_kind": "whale_onchain",
                    "lane": "high",
                    "priority": 52,
                    "title": address_label or f"{address[:6]}...{address[-4:]}",
                    "summary": summary or "链上巨鲸信号",
                    "badges": [],
                    "status_label": "新信号",
                    "status_tone": "info",
                    "occurred_at": occurred_at or _now(),
                    "source_url": tx_url,
                    "detail_url": tx_url,
                    "action_schema": {"type": "read"},
                    "meta_json": {
                        "address": address,
                        "address_label": address_label,
                        "chain_key": chain_key,
                        "activity_type": activity_type,
                        "direction": direction,
                    },
                }
            ]
        )

    def upsert_gate_market(
        self,
        *,
        event_id: int,
        symbol: str,
        display_name: str,
        title: str,
        content: str,
        mode: str,
        trigger_level: str,
        direction: str,
        occurred_at: datetime | None = None,
    ) -> None:
        is_live = mode == "live"
        self.store.upsert_feed_items(
            [
                {
                    "feed_item_id": f"gate_market:{event_id}",
                    "feed_kind": "gate_market",
                    "lane": "high",
                    "priority": 84,
                    "title": title,
                    "summary": content,
                    "badges": [
                        {"label": "标的", "value": f"{display_name} · {symbol}", "tone": "neutral"},
                        {"label": "方向", "value": "上破" if direction == "up" else "下破", "tone": "accent"},
                    ],
                    "status_label": "行情直发" if is_live else "行情挂后台",
                    "status_tone": "market",
                    "occurred_at": occurred_at or _now(),
                    "source_url": None,
                    "detail_url": None,
                    "action_schema": {"type": "read"},
                    "meta_json": {
                        "event_id": event_id,
                        "odaily_delivery_key": f"gate-market:{event_id}",
                        "source": "gate_market",
                        "symbol": symbol,
                        "mode": mode,
                        "trigger_level": trigger_level,
                        "direction": direction,
                    },
                }
            ]
        )

    def upsert_stock_market_breadth(
        self,
        *,
        event_id: str,
        title: str,
        content: str,
        direction: str,
        tier: str,
        asset_symbols: list[str],
        occurred_at: datetime | None = None,
    ) -> None:
        is_live = tier == "live"
        self.store.upsert_feed_items(
            [
                {
                    "feed_item_id": f"stock_market_breadth:{event_id}",
                    "feed_kind": "stock_market_breadth",
                    "lane": "high",
                    "priority": 86,
                    "title": title,
                    "summary": content,
                    "badges": [
                        {"label": "市场", "value": "美股", "tone": "neutral"},
                        {"label": "资产", "value": f"{len(asset_symbols)}只资产", "tone": "neutral"},
                        {"label": "方向", "value": "上涨" if direction == "up" else "下跌", "tone": "accent"},
                    ],
                    "status_label": "行情直发" if is_live else "行情挂后台",
                    "status_tone": "stock-market",
                    "occurred_at": occurred_at or _now(),
                    "source_url": None,
                    "detail_url": None,
                    "action_schema": {"type": "read"},
                    "meta_json": {
                        "event_id": event_id,
                        "odaily_delivery_key": f"stock-market:{event_id}",
                        "source": "stock_market",
                        "market": "us",
                        "direction": direction,
                        "tier": tier,
                        "broad": True,
                        "asset_count": len(asset_symbols),
                        "asset_symbols": asset_symbols,
                    },
                }
            ]
        )

    def upsert_meme_digest(
        self,
        *,
        job_id: int,
        address: str,
        platform: str,
        symbol: str,
        title: str,
        content: str,
        trigger_kind: str,
        market_cap: float,
        delivery_key: str | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        self.store.upsert_feed_items(
            [
                {
                    "feed_item_id": f"meme_digest:{job_id}",
                    "feed_kind": "meme_digest",
                    "lane": "high",
                    "priority": 82,
                    "title": title,
                    "summary": content,
                    "badges": [
                        {"label": "代币", "value": symbol, "tone": "accent"},
                        {"label": "触发", "value": "社群热议" if trigger_kind == "tg_burst" else "市值突破", "tone": "neutral"},
                    ],
                    "status_label": "Meme挂后台",
                    "status_tone": "meme",
                    "occurred_at": occurred_at or _now(),
                    "source_url": None,
                    "detail_url": None,
                    "action_schema": {"type": "read"},
                    "meta_json": {
                        "job_id": job_id,
                        "odaily_delivery_key": delivery_key,
                        "source": "meme_scanner",
                        "address": address,
                        "platform": platform,
                        "symbol": symbol,
                        "trigger_kind": trigger_kind,
                        "market_cap": market_cap,
                    },
                }
            ]
        )
