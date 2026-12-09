"""Small, short-lived search facts for cross-source Hyperliquid recall."""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .searcher import SearchDocument

TRADE_FACT_KEY = "hyperliquid_trade"
TRADE_FACT_TTL_MS = 6 * 60 * 60 * 1000
TRADE_FACT_MAX_BYTES = 384
TRADE_RECALL_LIMIT = 2
_ADDRESS = re.compile(r"(?<![0-9a-z])0x[0-9a-f]{40}(?![0-9a-f])")
_SHORT_ADDRESS = re.compile(r"(?<![0-9a-z])(0x[0-9a-f]{3,20})\s*(?:\.{2,3}|…|⋯)\s*([0-9a-f]{4,20})(?![0-9a-f])")
_COIN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,31}")
_TICKER_ALIASES = {"btc": ("比特币", "bitcoin"), "eth": ("以太坊", "ethereum"), "sol": ("solana",)}
_SIDES = {
    "short": re.compile(r"\bshort(?:s|ed|ing)?\b|做空|卖空|空单|空头|空仓|开空|平空"),
    "long": re.compile(r"\blong(?:s|ed|ing)?\b|做多|多单|多头|多仓|开多|平多"),
}


def _size(position: Any) -> Decimal | None:
    if position is None:
        return Decimal(0)
    if not isinstance(position, dict):
        return None
    raw = str(position.get("size", ""))
    if len(raw) > 32:
        return None
    try:
        size = Decimal(raw)
    except InvalidOperation:
        return None
    if not size.is_finite() or not -18 <= size.as_tuple().exponent <= 18 or size.adjusted() > 18:
        return None
    return size


def build_trade_fact(event: dict[str, Any], *, now_ms: int) -> dict[str, Any] | None:
    addresses = event.get("addresses") or []
    coin = event.get("coin")
    evidence = event.get("evidence") or {}
    actions = evidence.get("actions") or {}
    first, last = actions.get("first_fill_ms"), actions.get("last_fill_ms")
    if (len(addresses) != 1 or not isinstance(addresses[0], str)
            or not _ADDRESS.fullmatch(addresses[0].lower())
            or not isinstance(coin, str) or not _COIN.fullmatch(coin)
            or type(first) is not int or type(last) is not int
            or not 0 < first <= last <= now_ms or last <= now_ms - TRADE_FACT_TTL_MS
            or "previous_position" not in evidence or "position" not in evidence):
        return None
    before, after = _size(evidence["previous_position"]), _size(evidence["position"])
    if before is None or after is None or before == after:
        return None
    return {
        "address": addresses[0].lower(), "coin": coin, "side": "short" if (after or before) < 0 else "long",
        "before": str(before), "after": str(after), "first_ms": first, "last_ms": last,
    }


def add_trade_alias(fact: dict[str, Any], note: Any) -> dict[str, Any]:
    if isinstance(note, dict) and note.get("origin") != "auto" and isinstance(note.get("note"), str):
        name = note["note"].strip()
        if 0 < len(name) <= 48 and _alias_pattern(name) is not None:
            candidate = {**fact, "alias": name}
            if len(json.dumps(candidate, ensure_ascii=False, separators=(",", ":")).encode()) <= TRADE_FACT_MAX_BYTES:
                return candidate
    return fact


@lru_cache(maxsize=256)
def _alias_pattern(name: str) -> re.Pattern[str] | None:
    parts = [ch for ch in unicodedata.normalize("NFKC", name).casefold() if ch.isalnum()]
    if len(parts) < (4 if all(ch.isascii() for ch in parts) else 2):
        return None
    return re.compile(r"(?<![a-z0-9])" + r"[\s_.-]*".join(map(re.escape, parts)) + r"(?![a-z0-9])")


@lru_cache(maxsize=128)
def _coin_patterns(coin: str) -> tuple[re.Pattern[str], re.Pattern[str]]:
    ticker = coin.rsplit(":", 1)[-1].casefold()
    spellings = (coin.casefold(),) if ":" in coin else (ticker, *_TICKER_ALIASES.get(ticker, ()))
    token = r"(?<![a-z0-9])(?:" + "|".join(map(re.escape, spellings)) + r")(?![a-z0-9])"
    return re.compile(token), re.compile(r"(?<![a-z0-9$.,])([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:枚\s*)?\$?" + token)


def trade_recall_candidates(query: SearchDocument, documents: list[SearchDocument], *, now_ms: int) -> list[SearchDocument]:
    if query.source != "x" or not documents:
        return []
    text = unicodedata.normalize("NFKC", f"{(query.title or '')[:1000]}\n{query.content[:5000]}").casefold()
    sides = {side for side, pattern in _SIDES.items() if pattern.search(text)}
    if not sides:
        return []
    addresses = set(_ADDRESS.findall(text))
    shorts = _SHORT_ADDRESS.findall(text)
    as_of = min(now_ms, int(query.published_at.timestamp() * 1000)) if query.published_at else now_ms
    ranked: list[tuple[int, bool, int, str, SearchDocument]] = []
    by_coin: dict[str, set[Decimal] | None] = {}
    for doc in documents:
        fact = doc.metadata.get(TRADE_FACT_KEY)
        if not isinstance(fact, dict):
            continue
        last, first = fact.get("last_ms"), fact.get("first_ms")
        if (type(last) is not int or type(first) is not int or not 0 < first <= last <= now_ms
                or last <= now_ms - TRADE_FACT_TTL_MS or first > as_of or fact.get("side") not in sides):
            continue
        address, alias = fact.get("address"), fact.get("alias")
        if not isinstance(address, str) or not _ADDRESS.fullmatch(address):
            continue
        strength = 0
        if address in addresses:
            strength = 3
        elif not addresses and any(address.startswith(left) and address.endswith(right) for left, right in shorts):
            strength = 2
        elif not addresses and isinstance(alias, str) and (pattern := _alias_pattern(alias)) and pattern.search(text):
            strength = 1
        if not strength:
            continue
        coin = fact.get("coin")
        if not isinstance(coin, str) or not _COIN.fullmatch(coin):
            continue
        if coin not in by_coin:
            token, quantities = _coin_patterns(coin)
            by_coin[coin] = {Decimal(val.replace(",", "")) for val in quantities.findall(text) if len(val) <= 32} if token.search(text) else None
        values = by_coin[coin]
        before = _size({"size": fact.get("before")})
        after = _size({"size": fact.get("after")})
        if values is None or before is None or after is None:
            continue
        quantity_matches = bool(values.intersection({abs(before), abs(after), abs(after - before)}))
        ranked.append((strength, quantity_matches, last, address, doc))
    if not ranked:
        return []
    strongest = max(hit[0] for hit in ranked)
    matched_addresses = {address for strength, _, _, address, _ in ranked if strength == strongest}
    if strongest < 3 and len(matched_addresses) != 1:
        return []
    ranked = [hit for hit in ranked if hit[3] in matched_addresses]
    return [doc for _, _, _, _, doc in sorted(ranked, key=lambda hit: hit[:3], reverse=True)[:TRADE_RECALL_LIMIT]]


def trade_review_text(fact: Any) -> str:
    if not isinstance(fact, dict):
        return ""
    visible = {k: fact[k] for k in ("address", "alias", "coin", "side", "before", "after") if k in fact}
    for field in ("first_ms", "last_ms"):
        if type(fact.get(field)) is int:
            visible[field.replace("_ms", "_utc")] = datetime.fromtimestamp(fact[field] / 1000, UTC).isoformat()
    return json.dumps(visible, ensure_ascii=False, separators=(",", ":"))
