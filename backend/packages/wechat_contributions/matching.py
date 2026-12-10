from __future__ import annotations

from difflib import SequenceMatcher
import re
from typing import Any

DEFAULT_WECHAT_ALIASES: dict[str, tuple[str, ...]] = {
    "asher": ("Asher",),
    "azuma": ("Azuma",),
    "dc": ("Dc.", "Dc"),
    "golem": ("golem",),
    "harbour": ("知行合一",),
    "leo": ("OCC名誉署长ᠰᠡᠷᠭᠦᠯᠡᠩ", "OCC名誉署长"),
    "malvo": ("Lorne",),
    "shark": ("shark",),
    "wenser": ("Wenser.", "Wenser"),
    "zoey": ("干炸小黄鱼",),
}

_MONGOLIAN_RANGE = re.compile(r"[\u1800-\u18AF]+")
_NON_WORD_CJK = re.compile(r"[^\w\u4e00-\u9fff]+")


def normalize_match_text(text: str) -> str:
    """Normalize a newsflash title for similarity comparison."""
    cleaned = _MONGOLIAN_RANGE.sub("", str(text or ""))
    cleaned = _NON_WORD_CJK.sub("", cleaned)
    return cleaned.lower()


def normalize_sender_name(text: str) -> str:
    """Normalize a WeChat nickname (strip Mongolian script, punctuation, spaces)."""
    cleaned = _MONGOLIAN_RANGE.sub("", str(text or ""))
    cleaned = _NON_WORD_CJK.sub("", cleaned)
    return cleaned.lower()


def build_default_alias_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for person_key, aliases in DEFAULT_WECHAT_ALIASES.items():
        norm_person = person_key.strip().lower()
        mapping[normalize_sender_name(norm_person)] = norm_person
        for alias in aliases:
            norm_alias = normalize_sender_name(alias)
            if norm_alias:
                mapping[norm_alias] = norm_person
    return mapping


def resolve_contributor_person_key(
    sender_raw: str,
    *,
    is_self: bool = False,
    self_person_key: str | None = None,
    alias_map: dict[str, str] | None = None,
) -> str | None:
    """Resolve a WeChat sender nickname (or green self bubble) to a roster person_key."""
    if is_self and self_person_key:
        cleaned_self = self_person_key.strip().lower()
        if cleaned_self:
            return cleaned_self

    resolved_map = alias_map if alias_map is not None else build_default_alias_map()
    norm_sender = normalize_sender_name(sender_raw)
    if not norm_sender:
        return None
    if norm_sender in resolved_map:
        return resolved_map[norm_sender]

    if len(norm_sender) >= 4:
        matched_people: set[str] = set()
        for alias_norm, person_key in resolved_map.items():
            if len(alias_norm) < 4:
                continue
            if norm_sender in alias_norm or alias_norm in norm_sender:
                matched_people.add(person_key)
        if len(matched_people) == 1:
            return next(iter(matched_people))
    return None


def _common_prefix_len(a: str, b: str) -> int:
    limit = min(len(a), len(b))
    idx = 0
    while idx < limit and a[idx] == b[idx]:
        idx += 1
    return idx


def title_similarity(candidate_title: str, published_title: str) -> float:
    """Compute normalized title similarity (handles no-blank-line and truncated share cards)."""
    a = normalize_match_text(candidate_title)
    b = normalize_match_text(published_title)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(b) >= 12 and a.startswith(b):
        return 1.0
    if len(a) >= 15 and b.startswith(a):
        return 1.0
    cp = _common_prefix_len(a, b)
    if cp >= 16 and cp / min(len(a), len(b)) >= 0.70:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def find_best_newsflash_match(
    candidate_title: str,
    reference_items: list[dict[str, Any]],
    *,
    threshold: float = 0.80,
) -> tuple[dict[str, Any], float] | None:
    best_item: dict[str, Any] | None = None
    best_score = 0.0
    for item in reference_items:
        pub_title = str(item.get("title") or "").strip()
        if not pub_title:
            continue
        score = title_similarity(candidate_title, pub_title)
        if score > best_score:
            best_score = score
            best_item = item
    if best_item is not None and best_score >= threshold:
        return best_item, best_score
    return None
