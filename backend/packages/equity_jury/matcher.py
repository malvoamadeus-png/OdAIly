"""Fast law-firm spam filter + 146-company alias matcher."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def default_alias_path() -> Path:
    return Path(__file__).resolve().parent / "equities_146_aliases.json"


CASE_SENSITIVE_ALIASES: frozenset[str] = frozenset({
    "apple",
    "visa",
    "oracle",
    "windows",
    "threads",
    "llama",
    "foundry",
    "slack",
    "coherent",
    "confluence",
    "caterpillar",
    "snowflake",
    "firefly",
    "coke",
    "uber",
    "blackberry",
    "occidental",
})

_APPLE_NON_COMPANY_FOLLOWERS = (
    r"(?:orchards?|growers?|harvests?|juice|cider|pies?|farming|farmers?|crops?|"
    r"trees?|fruits?|vinegar|sauce|blossoms?|industry|varieties|picking|season)"
)

_WIRE_BODY_SPAM_RE = re.compile(
    r"ResearchAndMarkets\.com(?:'s|\u2019s)\s+offering"
    r"|Attorney\s+Advertising"
    r"|Prior\s+results\s+do\s+not\s+guarantee\s+a\s+similar\s+outcome"
    r"|Past\s+results\s+do\s+not\s+guarantee\s+future\s+outcomes",
    re.IGNORECASE,
)


def detect_equity_wire_spam(*, url: str = "", content: str = "", site_key: str = "") -> str | None:
    """Return a short spam reason for low-value wire press releases, else None."""
    norm_url = (url or "").strip().lower()
    norm_site = (site_key or "").strip().lower()
    if (norm_site == "globenewswire" or "globenewswire.com" in norm_url) and "/28124/" in norm_url:
        return "globenewswire_research_and_markets_org"
    hit = _WIRE_BODY_SPAM_RE.search(content or "")
    if hit is not None:
        return f"wire_body_spam:{hit.group(0)[:48]}"
    return None


@dataclass(slots=True, frozen=True)
class MatchResult:
    is_spam: bool
    matched_tickers: tuple[str, ...]
    spam_match: str | None = None

    @property
    def matched(self) -> bool:
        return (not self.is_spam) and bool(self.matched_tickers)


class EquityAliasMatcher:
    """Compiled regex matcher for the 146 Binance US-equity target companies."""

    def __init__(self, alias_data: dict[str, Any]) -> None:
        self.version = str(alias_data.get("version") or "v1")
        blacklist = [str(x).strip() for x in (alias_data.get("law_firm_blacklist") or []) if str(x).strip()]
        self._blacklist_re: re.Pattern[str] | None = (
            re.compile("|".join(re.escape(x) for x in blacklist), re.IGNORECASE)
            if blacklist
            else None
        )
        self._companies: list[tuple[str, re.Pattern[str]]] = []
        for entry in alias_data.get("companies") or []:
            tk = str(entry["ticker"]).strip()
            if not tk:
                continue
            strict_ticker_only = bool(entry.get("strict_ticker_only"))
            parts = [
                rf"\b(?:NYSE|NASDAQ|Nasdaq|AMEX|CBOE|OTCQX|NYSEARCA)[:\s]+{re.escape(tk)}\b",
                rf"\({re.escape(tk)}\)",
                rf"\${re.escape(tk)}\b",
            ]
            if not strict_ticker_only and len(tk) >= 3:
                parts.append(rf"(?-i:\b{re.escape(tk)}\b)")
            for alias in entry.get("aliases") or []:
                a = str(alias).strip()
                if len(a) < 2:
                    continue
                if a.lower() == "apple":
                    parts.append(rf"(?-i:\b{re.escape(a)}\b)(?!\s+{_APPLE_NON_COMPANY_FOLLOWERS}\b)")
                elif len(a) <= 3 or a.lower() in CASE_SENSITIVE_ALIASES:
                    parts.append(rf"(?-i:\b{re.escape(a)}\b)")
                else:
                    parts.append(rf"\b{re.escape(a)}\b")
            self._companies.append((tk, re.compile("|".join(parts), re.IGNORECASE)))

    @classmethod
    def from_file(cls, path: str | Path | None = None) -> "EquityAliasMatcher":
        target = Path(path) if path is not None else default_alias_path()
        data = json.loads(target.read_text(encoding="utf-8"))
        return cls(data)

    @property
    def company_count(self) -> int:
        return len(self._companies)

    def match(self, title: str, content: str = "") -> MatchResult:
        text = f"{(title or '').strip()}. {(content or '').strip()}".strip(". ")
        if not text:
            return MatchResult(is_spam=False, matched_tickers=())
        if self._blacklist_re is not None:
            spam_hit = self._blacklist_re.search(text)
            if spam_hit is not None:
                return MatchResult(is_spam=True, matched_tickers=(), spam_match=spam_hit.group(0))
        hits = tuple(tk for tk, pat in self._companies if pat.search(text))
        return MatchResult(is_spam=False, matched_tickers=hits)
