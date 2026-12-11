from __future__ import annotations

from typing import Any

_DISABLED_EFFORTS = frozenset({"none", "disabled", "off"})


def uses_deepseek_chat_compat(model: str) -> bool:
    """Return True for DeepSeek API and LiteLLM DeepSeek aliases."""
    normalized = (model or "").strip().lower()
    return normalized.startswith("deepseek") or normalized.startswith("odaily-deepseek")


def apply_chat_reasoning_params(
    body: dict[str, Any],
    *,
    model: str,
    reasoning_effort: str | None,
) -> None:
    """Apply chat-completions thinking/reasoning parameters consistently across providers."""
    effort = (reasoning_effort or "").strip()
    if not effort:
        return
    lowered_effort = effort.lower()
    if uses_deepseek_chat_compat(model) and lowered_effort in _DISABLED_EFFORTS:
        body["thinking"] = {"type": "disabled"}
        return
    body["reasoning_effort"] = effort
