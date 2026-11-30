import re

from packages.x_processing.formatter import DraftBrief, format_brief


def format_original(draft: DraftBrief) -> DraftBrief:
    content = re.sub(r"(?:\s*[（(]\s*金十\s*[）)]\s*[。.]?)+\s*$", "", draft.content)
    return format_brief(
        DraftBrief(title=draft.title, content=content),
        source_display_name="金十",
        append_source_suffix=True,
        preserve_wording=True,
    )
