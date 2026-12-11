from packages.x_processing.ai_client import OpenAIResponsesClient, generate_text_with_fallback


def test_chat_payload_can_omit_unsupported_response_format() -> None:
    client = OpenAIResponsesClient(
        api_key="test-key",
        api_style="chat_completions",
        timeout_seconds=1,
        max_attempts=1,
        backoff_seconds=0,
        omit_response_format=True,
    )

    payload = client._chat_completions_payload(
        model="gpt-6-luna",
        prompt="Return JSON.",
        text_format={
            "type": "json_schema",
            "name": "test",
            "schema": {"type": "object"},
            "strict": True,
        },
        reasoning_effort="medium",
    )

    assert "response_format" not in payload
    assert payload["reasoning_effort"] == "medium"


def test_chat_payload_can_omit_reasoning_effort() -> None:
    client = OpenAIResponsesClient(
        api_key="test-key",
        api_style="chat_completions",
        timeout_seconds=90,
        max_attempts=1,
        backoff_seconds=0,
        omit_reasoning_effort=True,
    )

    payload = client._chat_completions_payload(
        model="gpt-6-luna",
        prompt="Return JSON.",
        text_format=None,
        reasoning_effort="medium",
    )

    assert "reasoning_effort" not in payload


def test_deepseek_chat_payload_disables_thinking_for_none_and_forwards_effort_levels() -> None:
    client = OpenAIResponsesClient(
        api_key="test-key",
        api_style="chat_completions",
        timeout_seconds=30,
        max_attempts=1,
        backoff_seconds=0,
    )

    disabled_payload = client._chat_completions_payload(
        model="odaily-deepseek-fast",
        prompt="Return JSON.",
        text_format=None,
        reasoning_effort="none",
    )
    assert disabled_payload["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in disabled_payload

    for level in ("low", "high", "max"):
        level_payload = client._chat_completions_payload(
            model="odaily-deepseek-auditor",
            prompt="Return JSON.",
            text_format=None,
            reasoning_effort=level,
        )
        assert level_payload["reasoning_effort"] == level
        assert "thinking" not in level_payload


def test_generate_text_with_fallback_uses_fallback_on_primary_failure() -> None:
    calls: list[tuple[str, str | None]] = []

    class _FakeClient:
        def generate_text(self, *, model: str, prompt: str, text_format=None, reasoning_effort=None) -> str:
            calls.append((model, reasoning_effort))
            if model == "odaily-gpt-writer":
                raise RuntimeError("503 no auth available")
            return '{"ok":true}'

    result = generate_text_with_fallback(
        _FakeClient(),
        primary_model="odaily-gpt-writer",
        prompt="Write newsflash",
        reasoning_effort="medium",
        fallback_model="odaily-deepseek-auditor",
        fallback_reasoning_effort="max",
    )

    assert result.raw_output == '{"ok":true}'
    assert result.model == "odaily-deepseek-auditor"
    assert result.reasoning_effort == "max"
    assert calls == [("odaily-gpt-writer", "medium"), ("odaily-deepseek-auditor", "max")]
