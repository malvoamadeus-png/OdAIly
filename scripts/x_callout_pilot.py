from __future__ import annotations

import argparse
import csv
import json
import os
import sqlite3
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from dotenv import load_dotenv


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT_DIR = REPO_ROOT / "data" / "exports" / "x-callout-pilot"

OKX_HISTORY_CANDLES_URL = "https://www.okx.com/api/v5/market/history-candles"
OKX_CANDLES_URL = "https://www.okx.com/api/v5/market/candles"
BINANCE_KLINES_URL = "https://api.binance.com/api/v3/klines"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart"
FXTWITTER_STATUSES_URL = "https://api.fxtwitter.com/2/profile/{handle}/statuses"

HORIZONS: tuple[tuple[str, int], ...] = (
    ("1d", 24 * 3600),
    ("7d", 7 * 24 * 3600),
    ("30d", 30 * 24 * 3600),
)

# Canonical asset -> (provider, provider_symbol)
# provider in {"okx", "yahoo"}
EXPLICIT_ASSET_MAP: dict[str, tuple[str, str]] = {
    # Commodities / Macro / Indices
    "GOLD": ("yahoo", "GC=F"),
    "XAU": ("yahoo", "GC=F"),
    "SILVER": ("yahoo", "SI=F"),
    "XAG": ("yahoo", "SI=F"),
    "OIL": ("yahoo", "CL=F"),
    "CRUDE": ("yahoo", "CL=F"),
    "WTI": ("yahoo", "CL=F"),
    "BRENT": ("yahoo", "BZ=F"),
    "COPPER": ("yahoo", "HG=F"),
    "PLATINUM": ("yahoo", "PL=F"),
    "PALLADIUM": ("yahoo", "PA=F"),
    "NATGAS": ("yahoo", "NG=F"),
    "SPX": ("yahoo", "^GSPC"),
    "SP500": ("yahoo", "^GSPC"),
    "SPY": ("yahoo", "SPY"),
    "QQQ": ("yahoo", "QQQ"),
    "NASDAQ": ("yahoo", "^IXIC"),
    "IXIC": ("yahoo", "^IXIC"),
    "DOW": ("yahoo", "^DJI"),
    "DJI": ("yahoo", "^DJI"),
    "VIX": ("yahoo", "^VIX"),
    "DXY": ("yahoo", "DX-Y.NYB"),
    "USD": ("yahoo", "DX-Y.NYB"),
    "US10Y": ("yahoo", "^TNX"),
    "TNX": ("yahoo", "^TNX"),
    "TLT": ("yahoo", "TLT"),
    "VNQ": ("yahoo", "VNQ"),
    # Major Crypto
    "BTC": ("okx", "BTC-USDT"),
    "BITCOIN": ("okx", "BTC-USDT"),
    "ETH": ("okx", "ETH-USDT"),
    "ETHEREUM": ("okx", "ETH-USDT"),
    "SOL": ("okx", "SOL-USDT"),
    "SOLANA": ("okx", "SOL-USDT"),
    "XRP": ("okx", "XRP-USDT"),
    "DOGE": ("okx", "DOGE-USDT"),
    "BNB": ("okx", "BNB-USDT"),
    "ADA": ("okx", "ADA-USDT"),
    "AVAX": ("okx", "AVAX-USDT"),
    "LINK": ("okx", "LINK-USDT"),
    "SUI": ("okx", "SUI-USDT"),
    "TON": ("okx", "TON-USDT"),
    "LTC": ("okx", "LTC-USDT"),
    "BCH": ("okx", "BCH-USDT"),
    "DOT": ("okx", "DOT-USDT"),
    "UNI": ("okx", "UNI-USDT"),
    "AAVE": ("okx", "AAVE-USDT"),
    "PEPE": ("okx", "PEPE-USDT"),
    "SHIB": ("okx", "SHIB-USDT"),
    "HYPE": ("okx", "HYPE-USDT"),
    "TRUMP": ("okx", "TRUMP-USDT"),
    "XAUT": ("okx", "XAUT-USDT"),
    "PAXG": ("yahoo", "PAXG-USD"),
    # Crypto-adjacent & popular US stocks
    "MSTR": ("yahoo", "MSTR"),
    "COIN": ("yahoo", "COIN"),
    "NVDA": ("yahoo", "NVDA"),
    "TSLA": ("yahoo", "TSLA"),
    "AAPL": ("yahoo", "AAPL"),
    "MSFT": ("yahoo", "MSFT"),
    "META": ("yahoo", "META"),
    "AMZN": ("yahoo", "AMZN"),
    "GOOGL": ("yahoo", "GOOGL"),
    "IBIT": ("yahoo", "IBIT"),
    "SLV": ("yahoo", "SLV"),
    "GLD": ("yahoo", "GLD"),
}


def curl_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    timeout: int = 30,
    max_attempts: int = 5,
    backoff: float = 1.2,
) -> tuple[int, Any]:
    """Perform an HTTP request via curl.exe to avoid Windows Python TLS EOF flakiness."""
    temp_path: str | None = None
    try:
        cmd = [
            "curl.exe",
            "-sS",
            "--max-time",
            str(timeout),
            "-w",
            "\n__HTTP_STATUS__:%{http_code}",
        ]
        if method.upper() != "GET":
            cmd.extend(["-X", method.upper()])
        for k, v in (headers or {}).items():
            cmd.extend(["-H", f"{k}: {v}"])
        if json_body is not None:
            fd, temp_path = tempfile.mkstemp(suffix=".json")
            os.close(fd)
            Path(temp_path).write_text(json.dumps(json_body, ensure_ascii=False), encoding="utf-8")
            cmd.extend(["-H", "Content-Type: application/json", "--data-binary", f"@{temp_path}"])
        cmd.append(url)

        last_err: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if proc.returncode == 0 and "__HTTP_STATUS__:" in proc.stdout:
                body_text, status_part = proc.stdout.rsplit("__HTTP_STATUS__:", 1)
                status = int(status_part.strip() or "0")
                if status >= 500 or status == 429:
                    last_err = RuntimeError(f"HTTP {status} for {url}: {body_text[:200]}")
                else:
                    try:
                        return status, json.loads(body_text) if body_text.strip() else {}
                    except json.JSONDecodeError:
                        return status, {"_raw": body_text}
            else:
                last_err = RuntimeError(f"curl rc={proc.returncode}: {proc.stderr.strip()[:240]}")
            if attempt < max_attempts:
                time.sleep(backoff * attempt)
        raise RuntimeError(str(last_err) if last_err else f"Request failed: {url}")
    finally:
        if temp_path and os.path.exists(temp_path):
            os.remove(temp_path)


def _normalize_tweet(raw: dict[str, Any]) -> dict[str, Any]:
    author = raw.get("author") if isinstance(raw.get("author"), dict) else {}
    reposted_by = raw.get("reposted_by") if isinstance(raw.get("reposted_by"), dict) else {}
    quote = raw.get("quote") if isinstance(raw.get("quote"), dict) else {}
    return {
        "id": str(raw.get("id") or "").strip(),
        "created_at": str(raw.get("created_at") or "").strip(),
        "created_timestamp": int(raw.get("created_timestamp") or 0),
        "author_screen_name": str(author.get("screen_name") or "").strip(),
        "reposted_by_screen_name": str(reposted_by.get("screen_name") or "").strip(),
        "is_repost": bool(reposted_by.get("screen_name")),
        "in_reply_to": str(raw.get("replying_to") or "").strip(),
        "quote_author": str((quote.get("author") or {}).get("screen_name") or "").strip() if quote else "",
        "quote_text": str(quote.get("text") or "").strip() if quote else "",
        "text": str(raw.get("text") or raw.get("raw_text") or "").strip(),
        "url": str(raw.get("url") or "").strip(),
        "likes": raw.get("likes"),
        "reposts": raw.get("reposts") or raw.get("retweets"),
        "views": raw.get("views"),
    }


def fetch_profile_tweets(handle: str, out_path: Path, max_pages: int = 40) -> list[dict[str, Any]]:
    """Fetch public timeline from fxtwitter with cursor pagination and incremental save."""
    seen: dict[str, dict[str, Any]] = {}
    if out_path.exists():
        try:
            existing = json.loads(out_path.read_text(encoding="utf-8"))
            if isinstance(existing, list):
                for item in existing:
                    if isinstance(item, dict) and item.get("id"):
                        seen[str(item["id"])] = item
        except Exception:
            pass

    cursor = ""
    pages_fetched = 0
    for page in range(1, max_pages + 1):
        url = f"{FXTWITTER_STATUSES_URL.format(handle=handle)}?count=100"
        if cursor:
            url += f"&cursor={quote(cursor, safe='')}"
        status, payload = 0, {}
        for retry_idx in range(1, 6):
            status, payload = curl_json(
                url,
                headers={"User-Agent": "OdAIly-research/1.0", "Accept": "application/json"},
                timeout=25,
                max_attempts=5,
            )
            if status == 200 and isinstance(payload, dict) and payload.get("results"):
                break
            # fxtwitter intermittently returns transient 404/204 from upstream X pool rotation
            if status in (204, 404) or (status == 200 and not (payload or {}).get("results")):
                time.sleep(0.8 * retry_idx)
                continue
            break

        if status in (204, 404):
            print(f"[fetch] stop at page {page}: persistent HTTP {status}")
            break
        if status != 200 or not isinstance(payload, dict):
            raise RuntimeError(f"fxtwitter page {page} failed with status {status}: {str(payload)[:200]}")

        results = payload.get("results") or []
        pages_fetched = page
        new_in_page = 0
        for item in results:
            if not isinstance(item, dict):
                continue
            norm = _normalize_tweet(item)
            tid = norm["id"]
            if tid and tid not in seen:
                seen[tid] = norm
                new_in_page += 1
            elif tid:
                seen[tid] = norm

        next_cursor = str(((payload.get("cursor") or {}).get("bottom")) or "").strip()
        print(f"[fetch] page {page}: got={len(results)} new={new_in_page} total_unique={len(seen)}", flush=True)
        if page % 5 == 0:
            checkpoint = sorted(seen.values(), key=lambda x: int(x.get("created_timestamp") or 0), reverse=True)
            out_path.write_text(json.dumps(checkpoint, ensure_ascii=False, indent=2), encoding="utf-8")
        if not results or not next_cursor or next_cursor == cursor:
            print(f"[fetch] stop at page {page}: results={len(results)} has_next={bool(next_cursor)}")
            break
        cursor = next_cursor
        time.sleep(0.25)

    tweets = sorted(seen.values(), key=lambda x: int(x.get("created_timestamp") or 0), reverse=True)
    out_path.write_text(json.dumps(tweets, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[fetch] saved {len(tweets)} unique tweets across {pages_fetched} pages -> {out_path}")
    return tweets


EXTRACTION_SYSTEM_PROMPT = """你是一个严格、客观的金融推文观点抽取器。
你的任务是从 X/Twitter 账号发布的单条推文中，抽取【同时满足全部三项条件】的明确交易/方向观点：
1. 必须是明确、具体、可交易的资产（例如：Bitcoin/BTC、Ethereum/ETH、Solana/SOL、Gold/黄金、Silver/白银、Nvidia/NVDA、S&P 500/SPX、Oil/原油、US Dollar/DXY 等）。
   - 如果只泛称 "Crypto"、"Cryptocurrency"、"altcoins"、"stocks"、"the market"、"real estate"、"everything bubble"、"fiat" 等，没有在原文中明确点名具体可交易标的，一律不算有效信号，标记为 ambiguous_asset！
   - 严禁脑补或推断“Crypto 就是 Bitcoin”！只有原文明确写出 Bitcoin / BTC / $BTC 时才能抽取为 BTC；只写 "I am out of Crypto" 或 "Buy Crypto" 必须判为 ambiguous_asset，返回空 signals！
2. 必须是明确的看多(long)或看空/卖出(short)前瞻方向，或者正在/刚刚执行的明确买卖动作（如 "I bought BTC today", "sold my ETH", "Gold going to $4000"）。
   - 如果只是回忆很久以前的成交（如 "I paid $23,000 for my first Bitcoin"）、道歉勘误、纯新闻评论、或假设性问答未形成当下操作观点，一律不算有效信号，标记为 past_event 或 non_directional！
   - 如果只是表达“从很多年前起一直持有某资产”（如 "Since 2012 I have held/saved Bitcoin"）而没有新的买入/加仓或明确短期看涨断言，标为 non_directional！
   - 如果同一条推文对同一个资产既说“卖出”又说“我仍然非常看多”，立场互相冲突，不要强行挑一边，标为 non_directional！
3. 如果一条推文同时明确点名了多个具体资产并给出方向（例如 "Buying more Gold, Silver, and Bitcoin today"），请拆成多条信号输出（GOLD long, SILVER long, BTC long）。

canonical_asset 标准化规则：
- Bitcoin / BTC -> BTC
- Ethereum / ETH -> ETH
- Solana / SOL -> SOL
- Gold / 黄金 -> GOLD
- Silver / 白银 -> SILVER
- Crude Oil / Oil / 原油 -> OIL
- US Dollar / Dollar / USD -> DXY
- S&P 500 / S&P500 -> SPX
- Nasdaq -> NASDAQ
- 其它加密货币或美股请直接输出标准 ticker（如 XRP, DOGE, MSTR, NVDA, TSLA, TLT）。

请严格输出 JSON 对象，格式如下：
{
  "items": [
    {
      "tweet_id": "原样返回输入id",
      "skip_reason": null | "ambiguous_asset" | "past_event" | "non_directional" | "no_asset",
      "signals": [
        {
          "asset_raw": "原文资产词",
          "asset_canonical": "标准代码如 BTC / GOLD / SILVER",
          "direction": "long" | "short",
          "claim_type": "action_buy" | "action_sell" | "bullish_call" | "bearish_call",
          "rationale": "一句简短中文说明判断依据"
        }
      ]
    }
  ]
}
注意：当 signals 非空时，skip_reason 必须为 null；当 signals 为空时，skip_reason 必须为上述四个枚举之一。"""


def call_dashscope_batch(batch: list[dict[str, Any]], api_key: str, model: str = "qwen-plus") -> list[dict[str, Any]]:
    """Classify a batch of tweets using DashScope OpenAI-compatible chat completions."""
    user_payload = [
        {
            "tweet_id": t["id"],
            "created_at": t["created_at"],
            "text": t["text"],
            "quote_text": t.get("quote_text") or "",
        }
        for t in batch
    ]
    body = {
        "model": model,
        "temperature": 0.0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps({"tweets": user_payload}, ensure_ascii=False)},
        ],
    }
    status, resp = curl_json(
        "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        method="POST",
        headers={"Authorization": f"Bearer {api_key}"},
        json_body=body,
        timeout=60,
        max_attempts=4,
    )
    if status != 200:
        raise RuntimeError(f"DashScope error {status}: {str(resp)[:300]}")
    content = (((resp.get("choices") or [{}])[0]).get("message") or {}).get("content") or "{}"
    parsed = json.loads(content)
    items = parsed.get("items")
    if not isinstance(items, list):
        raise RuntimeError(f"Unexpected LLM JSON shape: {content[:300]}")
    return items


def extract_signals(
    tweets: list[dict[str, Any]],
    handle: str,
    out_path: Path,
    api_key: str,
    model: str = "qwen-plus",
    batch_size: int = 12,
) -> dict[str, dict[str, Any]]:
    """Run LLM extraction with per-tweet caching."""
    cached: dict[str, dict[str, Any]] = {}
    if out_path.exists():
        try:
            loaded = json.loads(out_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cached = loaded
        except Exception:
            pass

    # Apply deterministic post-filters even to cached extractions
    tweets_by_id_local = {t["id"]: t for t in tweets}
    for tid, ext in list(cached.items()):
        t = tweets_by_id_local.get(tid)
        if not t or not isinstance(ext, dict):
            continue
        full_text_cf = f"{t.get('text', '')} {t.get('quote_text', '')}".casefold()
        kept_sigs: list[dict[str, Any]] = []
        dedup_map: dict[tuple[str, str], dict[str, Any]] = {}
        orig_sigs = ext.get("signals") or []
        for s in orig_sigs:
            if not isinstance(s, dict):
                continue
            canon = str(s.get("asset_canonical") or "").strip().upper()
            direction = str(s.get("direction") or "").strip().lower()
            asset_raw = str(s.get("asset_raw") or "").strip()
            if asset_raw.casefold() in {"crypto", "cryptocurrency", "cryptocurrencies", "altcoin", "altcoins"}:
                continue
            if canon == "BTC" and "bitcoin" not in full_text_cf and "btc" not in full_text_cf:
                continue
            k = (canon, direction)
            if k not in dedup_map or str(s.get("claim_type") or "").startswith("action_"):
                dedup_map[k] = s
        kept_sigs = list(dedup_map.values())
        if orig_sigs and not kept_sigs:
            cached[tid] = {"tweet_id": tid, "skip_reason": "ambiguous_asset", "signals": []}
        elif kept_sigs != orig_sigs:
            cached[tid] = {"tweet_id": tid, "skip_reason": None, "signals": kept_sigs}

    handle_lower = handle.lstrip("@").casefold()
    to_process: list[dict[str, Any]] = []
    for t in tweets:
        tid = t["id"]
        if tid in cached:
            continue
        author_lower = (t.get("author_screen_name") or "").casefold()
        if t.get("is_repost") or (author_lower and author_lower != handle_lower):
            cached[tid] = {"tweet_id": tid, "skip_reason": "repost", "signals": []}
            continue
        if not (t.get("text") or "").strip():
            cached[tid] = {"tweet_id": tid, "skip_reason": "no_asset", "signals": []}
            continue
        to_process.append(t)

    print(f"[extract] cached={len(cached)}, pending_llm={len(to_process)}")
    for idx in range(0, len(to_process), batch_size):
        batch = to_process[idx : idx + batch_size]
        items = call_dashscope_batch(batch, api_key=api_key, model=model)
        by_id = {str(it.get("tweet_id") or ""): it for it in items if isinstance(it, dict)}
        for t in batch:
            tid = t["id"]
            item = by_id.get(tid) or {"tweet_id": tid, "skip_reason": "llm_missing", "signals": []}
            signals = item.get("signals") if isinstance(item.get("signals"), list) else []
            clean_signals = []
            for s in signals:
                if not isinstance(s, dict):
                    continue
                canon = str(s.get("asset_canonical") or "").strip().upper()
                direction = str(s.get("direction") or "").strip().lower()
                asset_raw = str(s.get("asset_raw") or "").strip()
                if not canon or direction not in ("long", "short"):
                    continue
                # Deterministic guard: never let generic "Crypto" be guessed as BTC
                full_text_cf = f"{t.get('text', '')} {t.get('quote_text', '')}".casefold()
                if asset_raw.casefold() in {"crypto", "cryptocurrency", "cryptocurrencies", "altcoin", "altcoins"}:
                    continue
                if canon == "BTC" and "bitcoin" not in full_text_cf and "btc" not in full_text_cf:
                    continue
                clean_signals.append(
                    {
                        "asset_raw": asset_raw,
                        "asset_canonical": canon,
                        "direction": direction,
                        "claim_type": str(s.get("claim_type") or "").strip(),
                        "rationale": str(s.get("rationale") or "").strip(),
                    }
                )
            # Deduplicate multiple mentions of the same (asset, direction) within one tweet
            dedup_per_tweet: dict[tuple[str, str], dict[str, Any]] = {}
            for s in clean_signals:
                k = (s["asset_canonical"], s["direction"])
                if k not in dedup_per_tweet or s["claim_type"].startswith("action_"):
                    dedup_per_tweet[k] = s
            clean_signals = list(dedup_per_tweet.values())
            skip_reason = None if clean_signals else (
                "ambiguous_asset" if signals else str(item.get("skip_reason") or "non_directional")
            )
            cached[tid] = {"tweet_id": tid, "skip_reason": skip_reason, "signals": clean_signals}
        out_path.write_text(json.dumps(cached, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[extract] processed {min(idx + batch_size, len(to_process))}/{len(to_process)}", flush=True)

    out_path.write_text(json.dumps(cached, ensure_ascii=False, indent=2), encoding="utf-8")
    return cached


@dataclass(frozen=True)
class Candle:
    ts: int  # Unix seconds (bar open)
    open: float
    high: float
    low: float
    close: float


class CandleStore:
    """SQLite-backed 1h candle cache for OKX and Yahoo Finance."""

    def __init__(self, db_path: Path) -> None:
        self.conn = sqlite3.connect(db_path)
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS candles_1h (
                provider TEXT NOT NULL,
                symbol TEXT NOT NULL,
                ts INTEGER NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                PRIMARY KEY (provider, symbol, ts)
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fetch_spans (
                provider TEXT NOT NULL,
                symbol TEXT NOT NULL,
                min_ts INTEGER NOT NULL,
                max_ts INTEGER NOT NULL,
                PRIMARY KEY (provider, symbol)
            )
            """
        )
        self.conn.commit()

    def get_candles(self, provider: str, symbol: str, start_ts: int, end_ts: int) -> list[Candle]:
        rows = self.conn.execute(
            """
            SELECT ts, open, high, low, close
            FROM candles_1h
            WHERE provider=? AND symbol=? AND ts>=? AND ts<=?
            ORDER BY ts ASC
            """,
            (provider, symbol, start_ts, end_ts),
        ).fetchall()
        return [Candle(ts=r[0], open=r[1], high=r[2], low=r[3], close=r[4]) for r in rows]

    def has_span(self, provider: str, symbol: str, start_ts: int, end_ts: int) -> bool:
        row = self.conn.execute(
            "SELECT min_ts, max_ts FROM fetch_spans WHERE provider=? AND symbol=?",
            (provider, symbol),
        ).fetchone()
        if not row:
            return False
        return row[0] <= start_ts and row[1] >= end_ts

    def save_candles(self, provider: str, symbol: str, candles: list[Candle], span_min: int, span_max: int) -> None:
        if candles:
            self.conn.executemany(
                """
                INSERT OR REPLACE INTO candles_1h(provider, symbol, ts, open, high, low, close)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [(provider, symbol, c.ts, c.open, c.high, c.low, c.close) for c in candles],
            )
        existing = self.conn.execute(
            "SELECT min_ts, max_ts FROM fetch_spans WHERE provider=? AND symbol=?",
            (provider, symbol),
        ).fetchone()
        new_min = min(span_min, existing[0]) if existing else span_min
        new_max = max(span_max, existing[1]) if existing else span_max
        self.conn.execute(
            "INSERT OR REPLACE INTO fetch_spans(provider, symbol, min_ts, max_ts) VALUES (?, ?, ?, ?)",
            (provider, symbol, new_min, new_max),
        )
        self.conn.commit()


def fetch_okx_1h(symbol: str, start_ts: int, end_ts: int) -> list[Candle]:
    """Fetch 1h candles from OKX spot/history-candles across [start_ts, end_ts]."""
    candles: dict[int, Candle] = {}
    after_ms = (end_ts + 3600) * 1000
    start_ms = (start_ts - 3600) * 1000

    # First grab latest active candles (last ~100h) if near present
    for endpoint in (OKX_CANDLES_URL,):
        url = f"{endpoint}?instId={symbol}&bar=1H&limit=100"
        status, payload = curl_json(url, timeout=20)
        if status == 200 and isinstance(payload, dict) and payload.get("code") == "0":
            for row in payload.get("data") or []:
                ts = int(row[0]) // 1000
                candles[ts] = Candle(ts, float(row[1]), float(row[2]), float(row[3]), float(row[4]))

    cursor_ms = after_ms
    for _ in range(320):
        url = f"{OKX_HISTORY_CANDLES_URL}?instId={symbol}&bar=1H&after={cursor_ms}&limit=100"
        status, payload = curl_json(url, timeout=20)
        if status != 200 or not isinstance(payload, dict) or payload.get("code") != "0":
            break
        rows = payload.get("data") or []
        if not rows:
            break
        oldest_ms = None
        for row in rows:
            ms = int(row[0])
            ts = ms // 1000
            candles[ts] = Candle(ts, float(row[1]), float(row[2]), float(row[3]), float(row[4]))
            if oldest_ms is None or ms < oldest_ms:
                oldest_ms = ms
        if oldest_ms is None or oldest_ms <= start_ms or oldest_ms >= cursor_ms:
            break
        cursor_ms = oldest_ms
        time.sleep(0.06)

    return sorted([c for c in candles.values() if start_ts - 7200 <= c.ts <= end_ts + 7200], key=lambda c: c.ts)


def _fetch_yahoo_chart(symbol: str, interval: str, p1: int, p2: int) -> list[Candle]:
    if p1 >= p2:
        return []
    url = f"{YAHOO_CHART_URL}/{symbol}?interval={interval}&period1={p1}&period2={p2}&includePrePost=false"
    status, payload = curl_json(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
        timeout=25,
    )
    if status != 200 or not isinstance(payload, dict):
        return []
    results = (payload.get("chart") or {}).get("result") or []
    if not results:
        return []
    r0 = results[0]
    timestamps = r0.get("timestamp") or []
    quote = (((r0.get("indicators") or {}).get("quote")) or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    candles: list[Candle] = []
    for i, ts in enumerate(timestamps):
        o = opens[i] if i < len(opens) else None
        h = highs[i] if i < len(highs) else None
        l = lows[i] if i < len(lows) else None
        c = closes[i] if i < len(closes) else None
        if None in (ts, o, h, l, c):
            continue
        candles.append(Candle(int(ts), float(o), float(h), float(l), float(c)))
    return sorted(candles, key=lambda c: c.ts)


def fetch_yahoo_1h(symbol: str, start_ts: int, end_ts: int) -> list[Candle]:
    """Fetch 1h candles (up to ~720d back) and fill older history with 1d candles."""
    now = int(time.time())
    cutoff_1h = now - 720 * 86400
    p1_1h = max(start_ts - 7 * 86400, cutoff_1h)
    p2_1h = min(end_ts + 7 * 86400, now)
    hourly = _fetch_yahoo_chart(symbol, "1h", p1_1h, p2_1h)

    merged: dict[int, Candle] = {c.ts: c for c in hourly}
    if start_ts < cutoff_1h:
        daily = _fetch_yahoo_chart(symbol, "1d", start_ts - 7 * 86400, cutoff_1h + 3 * 86400)
        for c in daily:
            if c.ts < cutoff_1h and c.ts not in merged:
                merged[c.ts] = c
    return sorted(merged.values(), key=lambda c: c.ts)


def resolve_provider(asset_canonical: str, store: CandleStore, start_ts: int, end_ts: int) -> tuple[str, str] | None:
    """Resolve canonical asset to (provider, provider_symbol), testing fallback if unmapped."""
    key = asset_canonical.strip().upper()
    if key in EXPLICIT_ASSET_MAP:
        return EXPLICIT_ASSET_MAP[key]

    # Try OKX spot, then OKX perpetual swap, then Yahoo direct ticker
    for okx_sym in (f"{key}-USDT", f"{key}-USDT-SWAP"):
        okx_candles = fetch_okx_1h(okx_sym, start_ts, end_ts)
        if okx_candles:
            store.save_candles("okx", okx_sym, okx_candles, start_ts, end_ts)
            return ("okx", okx_sym)

    yahoo_candles = fetch_yahoo_1h(key, start_ts, end_ts)
    if yahoo_candles:
        store.save_candles("yahoo", key, yahoo_candles, start_ts, end_ts)
        return ("yahoo", key)
    return None


def ensure_candles(
    provider: str,
    symbol: str,
    store: CandleStore,
    start_ts: int,
    end_ts: int,
) -> list[Candle]:
    if not store.has_span(provider, symbol, start_ts, end_ts):
        if provider == "okx":
            fetched = fetch_okx_1h(symbol, start_ts, end_ts)
        elif provider == "yahoo":
            fetched = fetch_yahoo_1h(symbol, start_ts, end_ts)
        else:
            fetched = []
        store.save_candles(provider, symbol, fetched, start_ts, end_ts)
    return store.get_candles(provider, symbol, start_ts - 7200, end_ts + 7 * 86400)


def evaluate_signal(
    *,
    tweet: dict[str, Any],
    signal: dict[str, Any],
    provider: str,
    symbol: str,
    candles: list[Candle],
    now_ts: int,
) -> dict[str, Any]:
    """Compute entry price and 1d/7d/30d return + MFE/MAE metrics."""
    tweet_ts = int(tweet["created_timestamp"])
    max_entry_delay = 6 * 3600 if provider == "okx" else 96 * 3600
    entry_bar = next((c for c in candles if c.ts >= tweet_ts), None)

    base = {
        "tweet_id": tweet["id"],
        "created_at": tweet["created_at"],
        "created_ts": tweet_ts,
        "url": tweet["url"],
        "asset_raw": signal["asset_raw"],
        "asset": signal["asset_canonical"],
        "direction": signal["direction"],
        "claim_type": signal["claim_type"],
        "rationale": signal["rationale"],
        "provider": provider,
        "symbol": symbol,
        "text": tweet["text"].replace("\n", " "),
        "entry_ts": None,
        "entry_price": None,
        "entry_delay_hours": None,
    }

    if entry_bar is None or (entry_bar.ts - tweet_ts) > max_entry_delay:
        for h_name, _ in HORIZONS:
            base[f"{h_name}_status"] = "no_entry_data"
            base[f"{h_name}_dir_return_pct"] = None
            base[f"{h_name}_raw_return_pct"] = None
            base[f"{h_name}_mfe_pct"] = None
            base[f"{h_name}_mae_pct"] = None
        return base

    p0 = entry_bar.open
    base["entry_ts"] = entry_bar.ts
    base["entry_price"] = round(p0, 6)
    base["entry_delay_hours"] = round((entry_bar.ts - tweet_ts) / 3600.0, 2)

    sign = 1.0 if signal["direction"] == "long" else -1.0
    for h_name, h_sec in HORIZONS:
        target_ts = entry_bar.ts + h_sec
        if target_ts > now_ts:
            base[f"{h_name}_status"] = "horizon_not_elapsed"
            base[f"{h_name}_dir_return_pct"] = None
            base[f"{h_name}_raw_return_pct"] = None
            base[f"{h_name}_mfe_pct"] = None
            base[f"{h_name}_mae_pct"] = None
            continue

        # Target bar: closest bar at or after target_ts (or last bar within 12h before if market closed at exact end)
        max_exit_gap = 6 * 3600 if provider == "okx" else 96 * 3600
        exit_bar = next((c for c in candles if c.ts >= target_ts and (c.ts - target_ts) <= max_exit_gap), None)
        if exit_bar is None:
            prior = [c for c in candles if entry_bar.ts <= c.ts <= target_ts and (target_ts - c.ts) <= max_exit_gap]
            exit_bar = prior[-1] if prior else None

        if exit_bar is None or p0 <= 0:
            base[f"{h_name}_status"] = "no_exit_data"
            base[f"{h_name}_dir_return_pct"] = None
            base[f"{h_name}_raw_return_pct"] = None
            base[f"{h_name}_mfe_pct"] = None
            base[f"{h_name}_mae_pct"] = None
            continue

        window_bars = [c for c in candles if entry_bar.ts <= c.ts <= exit_bar.ts]
        raw_ret = ((exit_bar.close - p0) / p0) * 100.0
        dir_ret = raw_ret * sign

        if signal["direction"] == "long":
            mfe = max(((b.high - p0) / p0) * 100.0 for b in window_bars)
            mae = min(((b.low - p0) / p0) * 100.0 for b in window_bars)
        else:
            mfe = max(((p0 - b.low) / p0) * 100.0 for b in window_bars)
            mae = min(((p0 - b.high) / p0) * 100.0 for b in window_bars)

        base[f"{h_name}_status"] = "complete"
        base[f"{h_name}_dir_return_pct"] = round(dir_ret, 3)
        base[f"{h_name}_raw_return_pct"] = round(raw_ret, 3)
        base[f"{h_name}_mfe_pct"] = round(mfe, 3)
        base[f"{h_name}_mae_pct"] = round(mae, 3)

    return base


def apply_cooldown(rows: list[dict[str, Any]], cooldown_days: int = 7) -> list[dict[str, Any]]:
    """Keep first call per (asset, direction) within a rolling cooldown window."""
    ordered = sorted(rows, key=lambda r: r["created_ts"])
    last_seen: dict[tuple[str, str], int] = {}
    kept: list[dict[str, Any]] = []
    cooldown_sec = cooldown_days * 86400
    for r in ordered:
        key = (r["asset"], r["direction"])
        prev_ts = last_seen.get(key)
        if prev_ts is not None and (r["created_ts"] - prev_ts) < cooldown_sec:
            continue
        last_seen[key] = r["created_ts"]
        kept.append(r)
    return kept


def summarize_horizon(rows: list[dict[str, Any]], h_name: str) -> dict[str, Any]:
    complete = [r for r in rows if r.get(f"{h_name}_status") == "complete"]
    not_elapsed = sum(1 for r in rows if r.get(f"{h_name}_status") == "horizon_not_elapsed")
    no_data = sum(1 for r in rows if r.get(f"{h_name}_status") in ("no_entry_data", "no_exit_data", "unsupported_asset"))
    rets = sorted(float(r[f"{h_name}_dir_return_pct"]) for r in complete)
    mfes = [float(r[f"{h_name}_mfe_pct"]) for r in complete]
    maes = [float(r[f"{h_name}_mae_pct"]) for r in complete]
    if not rets:
        return {
            "complete": 0,
            "not_elapsed": not_elapsed,
            "no_data": no_data,
            "win_rate_pct": None,
            "avg_return_pct": None,
            "median_return_pct": None,
            "avg_mfe_pct": None,
            "avg_mae_pct": None,
        }
    wins = sum(1 for v in rets if v > 0)
    mid = len(rets) // 2
    median = rets[mid] if len(rets) % 2 == 1 else (rets[mid - 1] + rets[mid]) / 2.0
    return {
        "complete": len(rets),
        "not_elapsed": not_elapsed,
        "no_data": no_data,
        "win_rate_pct": round((wins / len(rets)) * 100.0, 2),
        "avg_return_pct": round(sum(rets) / len(rets), 3),
        "median_return_pct": round(median, 3),
        "avg_mfe_pct": round(sum(mfes) / len(mfes), 3),
        "avg_mae_pct": round(sum(maes) / len(maes), 3),
    }


def render_markdown(
    *,
    handle: str,
    tweets: list[dict[str, Any]],
    extractions: dict[str, dict[str, Any]],
    all_rows: list[dict[str, Any]],
    dedup_rows: list[dict[str, Any]],
    unsupported_assets: Counter[str],
) -> str:
    oldest = tweets[-1]["created_at"] if tweets else "N/A"
    newest = tweets[0]["created_at"] if tweets else "N/A"
    skip_counts = Counter(v.get("skip_reason") or "valid" for v in extractions.values())

    lines: list[str] = [
        f"# X 账号观点回测调研报告：`@{handle}`",
        "",
        f"- **回溯推文总数（去重后）**：{len(tweets)} 条",
        f"- **时间覆盖区间（UTC）**：`{oldest}` ~ `{newest}`",
        f"- **抽取信号总条数（含一推多资产）**：{len(all_rows)} 条",
        f"- **7 天冷却去重后信号数**：{len(dedup_rows)} 条",
        "",
        "## 1. 样本漏斗与过滤原因统计（按推文维度）",
        "",
        "| 分类 | 推文数 | 说明 |",
        "|---|---:|---|",
        f"| `valid` | {skip_counts.get('valid', 0)} | 明确资产 + 明确方向 |",
        f"| `ambiguous_asset` | {skip_counts.get('ambiguous_asset', 0)} | 泛指资产（如 Crypto / 宏观崩盘未点名） |",
        f"| `non_directional` | {skip_counts.get('non_directional', 0)} | 无明确多空或非可交易表态 |",
        f"| `past_event` | {skip_counts.get('past_event', 0)} | 回忆历史交易/成本澄清 |",
        f"| `no_asset` | {skip_counts.get('no_asset', 0)} | 未涉及金融资产 |",
        f"| `repost` | {skip_counts.get('repost', 0)} | 转推或非本人原发 |",
    ]
    if unsupported_assets:
        lines.append(f"\n> 未匹配到行情源的资产计数：{dict(unsupported_assets)}")

    for title, subset in [
        ("2. 整体回测表现（全量有效信号）", all_rows),
        ("3. 整体回测表现（7 天同向冷却去重）", dedup_rows),
    ]:
        lines.extend(["", f"## {title}", "", "| 周期 | 完整样本 | 未满期 | 缺行情 | 方向胜率 | 平均收益 | 中位收益 | 平均 MFE | 平均 MAE |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|"])
        for h_name, _ in HORIZONS:
            s = summarize_horizon(subset, h_name)
            fmt = lambda v, suf="%": f"{v}{suf}" if v is not None else "-"
            lines.append(
                f"| {h_name} | {s['complete']} | {s['not_elapsed']} | {s['no_data']} | "
                f"{fmt(s['win_rate_pct'])} | {fmt(s['avg_return_pct'])} | {fmt(s['median_return_pct'])} | "
                f"{fmt(s['avg_mfe_pct'])} | {fmt(s['avg_mae_pct'])} |"
            )

    # Breakdown by (asset, direction) on deduplicated rows
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in dedup_rows:
        grouped[(r["asset"], r["direction"])].append(r)

    lines.extend([
        "",
        "## 4. 分资产 × 方向表现（7 天冷却去重）",
        "",
        "| 资产 | 方向 | 信号数 | 1d 胜率 / 均益 | 7d 胜率 / 均益 | 30d 胜率 / 均益 |",
        "|---|---|---:|---|---|---|",
    ])
    for (asset, direction), items in sorted(grouped.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        cells = []
        for h_name, _ in HORIZONS:
            s = summarize_horizon(items, h_name)
            if s["complete"] == 0:
                cells.append(f"- (n=0/{len(items)})")
            else:
                cells.append(f"{s['win_rate_pct']}% / {s['avg_return_pct']}% (n={s['complete']})")
        lines.append(f"| {asset} | {direction} | {len(items)} | {cells[0]} | {cells[1]} | {cells[2]} |")

    # Sample extracted signals for human audit
    lines.extend([
        "",
        "## 5. 入选信号明细抽检（按时间倒序前 30 条）",
        "",
        "| 时间 (UTC) | 资产 | 方向 | 类型 | 1d 收益 | 7d 收益 | 30d 收益 | 依据与原文摘要 |",
        "|---|---|---|---|---:|---:|---:|---|",
    ])
    for r in sorted(all_rows, key=lambda x: x["created_ts"], reverse=True)[:30]:
        f_ret = lambda k: f"{r[k]}%" if r.get(k) is not None else r.get(k.replace("_dir_return_pct", "_status"), "-")
        dt_str = datetime.fromtimestamp(r["created_ts"], tz=UTC).strftime("%Y-%m-%d %H:%M")
        snippet = r["text"][:90].replace("|", " ")
        lines.append(
            f"| {dt_str} | {r['asset']} ({r['symbol']}) | {r['direction']} | {r['claim_type']} | "
            f"{f_ret('1d_dir_return_pct')} | {f_ret('7d_dir_return_pct')} | {f_ret('30d_dir_return_pct')} | "
            f"{r['rationale']} — [{snippet}...]({r['url']}) |"
        )

    return "\n".join(lines) + "\n"


def main() -> None:
    load_dotenv(REPO_ROOT / ".env")
    parser = argparse.ArgumentParser(description="X trader opinion backtest pilot")
    parser.add_argument("--handle", default="theRealKiyosaki")
    parser.add_argument("--max-pages", type=int, default=40)
    parser.add_argument("--model", default="qwen-plus")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--reextract", action="store_true")
    parser.add_argument("--skip-fetch", action="store_true")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    handle = args.handle.lstrip("@")

    raw_path = out_dir / f"{handle}_raw.json"
    ext_path = out_dir / f"{handle}_extractions.json"
    cache_db = out_dir / "candles_cache.sqlite"
    if args.reextract and ext_path.exists():
        ext_path.unlink()

    if args.skip_fetch and raw_path.exists():
        tweets = json.loads(raw_path.read_text(encoding="utf-8"))
    else:
        tweets = fetch_profile_tweets(handle, raw_path, max_pages=args.max_pages)
    if not tweets:
        raise RuntimeError("No tweets fetched")

    dashscope_key = os.getenv("DASHSCOPE_API_KEY") or ""
    if not dashscope_key:
        raise RuntimeError("DASHSCOPE_API_KEY missing in .env")

    extractions = extract_signals(tweets, handle=handle, out_path=ext_path, api_key=dashscope_key, model=args.model)

    tweets_by_id = {t["id"]: t for t in tweets}
    now_ts = int(time.time())
    store = CandleStore(cache_db)

    # Collect span per canonical asset
    asset_spans: dict[str, tuple[int, int]] = {}
    candidate_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for tid, ext in extractions.items():
        tweet = tweets_by_id.get(tid)
        if not tweet:
            continue
        for sig in ext.get("signals") or []:
            candidate_pairs.append((tweet, sig))
            canon = sig["asset_canonical"]
            t_ts = int(tweet["created_timestamp"])
            lo = t_ts - 7200
            hi = min(now_ts, t_ts + 35 * 86400)
            if canon in asset_spans:
                prev_lo, prev_hi = asset_spans[canon]
                asset_spans[canon] = (min(prev_lo, lo), max(prev_hi, hi))
            else:
                asset_spans[canon] = (lo, hi)

    provider_by_asset: dict[str, tuple[str, str] | None] = {}
    candles_by_asset: dict[str, list[Candle]] = {}
    for canon, (lo, hi) in sorted(asset_spans.items()):
        resolved = resolve_provider(canon, store, lo, hi)
        provider_by_asset[canon] = resolved
        if resolved:
            prov, sym = resolved
            candles_by_asset[canon] = ensure_candles(prov, sym, store, lo, hi)
            print(f"[market] {canon} -> {prov}:{sym} ({len(candles_by_asset[canon])} bars)")
        else:
            print(f"[market] {canon} -> UNSUPPORTED")

    all_rows: list[dict[str, Any]] = []
    unsupported_assets: Counter[str] = Counter()
    for tweet, sig in candidate_pairs:
        canon = sig["asset_canonical"]
        resolved = provider_by_asset.get(canon)
        if not resolved:
            unsupported_assets[canon] += 1
            row = {
                "tweet_id": tweet["id"],
                "created_at": tweet["created_at"],
                "created_ts": int(tweet["created_timestamp"]),
                "url": tweet["url"],
                "asset_raw": sig["asset_raw"],
                "asset": canon,
                "direction": sig["direction"],
                "claim_type": sig["claim_type"],
                "rationale": sig["rationale"],
                "provider": "",
                "symbol": "",
                "text": tweet["text"].replace("\n", " "),
                "entry_ts": None,
                "entry_price": None,
                "entry_delay_hours": None,
            }
            for h_name, _ in HORIZONS:
                row[f"{h_name}_status"] = "unsupported_asset"
                row[f"{h_name}_dir_return_pct"] = None
                row[f"{h_name}_raw_return_pct"] = None
                row[f"{h_name}_mfe_pct"] = None
                row[f"{h_name}_mae_pct"] = None
            all_rows.append(row)
            continue

        prov, sym = resolved
        candles = candles_by_asset.get(canon, [])
        all_rows.append(evaluate_signal(tweet=tweet, signal=sig, provider=prov, symbol=sym, candles=candles, now_ts=now_ts))

    dedup_rows = apply_cooldown(all_rows, cooldown_days=7)

    # Save outputs
    csv_path = out_dir / f"{handle}_events.csv"
    if all_rows:
        fieldnames = list(all_rows[0].keys())
        with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(all_rows)

    md_text = render_markdown(
        handle=handle,
        tweets=tweets,
        extractions=extractions,
        all_rows=all_rows,
        dedup_rows=dedup_rows,
        unsupported_assets=unsupported_assets,
    )
    md_path = out_dir / f"{handle}_report.md"
    md_path.write_text(md_text, encoding="utf-8")

    summary_path = out_dir / f"{handle}_summary.json"
    summary_path.write_text(
        json.dumps(
            {
                "handle": handle,
                "tweets_total": len(tweets),
                "signals_total": len(all_rows),
                "signals_dedup_7d": len(dedup_rows),
                "unsupported_assets": dict(unsupported_assets),
                "overall": {h: summarize_horizon(all_rows, h) for h, _ in HORIZONS},
                "dedup_7d": {h: summarize_horizon(dedup_rows, h) for h, _ in HORIZONS},
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[done] report={md_path} csv={csv_path} summary={summary_path}")


if __name__ == "__main__":
    main()
