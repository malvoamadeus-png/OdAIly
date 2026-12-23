"""Local 3-model equity news jury package (146 target companies + HEAT scoring)."""
from .client import (
    DEFAULT_EQUITY_JURY_THRESHOLD,
    DEFAULT_EQUITY_JURY_URL,
    VALID_JURY_MODES,
    get_jury_mode,
    get_jury_threshold,
    get_jury_timeout_seconds,
    get_jury_url,
    score_remote,
)
from .matcher import EquityAliasMatcher, MatchResult, default_alias_path, detect_equity_wire_spam

__all__ = [
    "DEFAULT_EQUITY_JURY_THRESHOLD",
    "DEFAULT_EQUITY_JURY_URL",
    "EquityAliasMatcher",
    "MatchResult",
    "VALID_JURY_MODES",
    "default_alias_path",
    "detect_equity_wire_spam",
    "get_jury_mode",
    "get_jury_threshold",
    "get_jury_timeout_seconds",
    "get_jury_url",
    "score_remote",
]
