from __future__ import annotations

import re

from packages.x_processing.formatter import DraftBrief, format_brief


_ODAILY_PREFIX_PATTERN = re.compile(r"^Odaily星球日报讯\s*")
_BRACKET_TITLE_PATTERN = re.compile(r"^【([^】]+)】\s*")
_JIN10_LEAD_PREFIX_PATTERN = re.compile(
    r"^金十[\u4e00-\u9fff]{0,4}\s*\d{1,2}\s*月\s*\d{1,2}\s*日讯\s*[，,：:]?\s*"
)
_TRAILING_JIN10_PATTERN = re.compile(r"(?:\s*[（(]\s*金十\s*[）)]\s*[。.]?)+\s*$")


def _compact(value: str) -> str:
    return re.sub(r"\s+", "", value)


def _strip_jin10_prefixes(title: str, content: str) -> tuple[str, str]:
    body = _ODAILY_PREFIX_PATTERN.sub("", content.strip(), count=1)
    bracket_match = _BRACKET_TITLE_PATTERN.match(body)
    if bracket_match:
        bracket_title = bracket_match.group(1).strip()
        after_bracket = body[bracket_match.end() :]
        lead_match = _JIN10_LEAD_PREFIX_PATTERN.match(after_bracket)
        if lead_match:
            candidate = after_bracket[lead_match.end() :].strip()
            if candidate:
                return (title or bracket_title), candidate
        elif title and _compact(bracket_title) == _compact(title):
            candidate = after_bracket.strip()
            if candidate:
                return title, candidate
        elif not title:
            candidate = after_bracket.strip()
            if candidate:
                return bracket_title, candidate
        return title, body

    lead_match = _JIN10_LEAD_PREFIX_PATTERN.match(body)
    if lead_match:
        candidate = body[lead_match.end() :].strip()
        if candidate:
            return title, candidate
    return title, body


def format_original(draft: DraftBrief) -> DraftBrief:
    content = _TRAILING_JIN10_PATTERN.sub("", draft.content)
    title, content = _strip_jin10_prefixes(draft.title.strip(), content)
    return format_brief(
        DraftBrief(title=title, content=content),
        source_display_name="金十",
        append_source_suffix=True,
        preserve_wording=True,
    )
