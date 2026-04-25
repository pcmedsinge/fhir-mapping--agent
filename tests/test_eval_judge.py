"""Tests for the LLM judge."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from fhir_mapping_agent.eval.judge import (
    JudgeResult,
    OpenAIJudge,
    StubJudge,
)


async def test_stub_judge_returns_configured_score() -> None:
    judge = StubJudge(score=0.85, justification="looks good")
    result = await judge.score({"a": 1}, {"a": 1})
    assert isinstance(result, JudgeResult)
    assert result.score == 0.85
    assert result.justification == "looks good"


async def test_stub_judge_default_is_perfect_score() -> None:
    judge = StubJudge()
    result = await judge.score({}, {})
    assert result.score == 1.0


def test_judge_result_rejects_out_of_range_scores() -> None:
    with pytest.raises(ValueError):
        JudgeResult(score=1.5, justification="impossible")
    with pytest.raises(ValueError):
        JudgeResult(score=-0.1, justification="impossible")


async def test_openai_judge_parses_valid_response() -> None:
    """OpenAIJudge correctly parses a well-formed JSON response."""
    fake_client = MagicMock()
    fake_message = MagicMock()
    fake_message.content = '{"score": 0.92, "justification": "missing optional telecom"}'
    fake_choice = MagicMock(message=fake_message)
    fake_response = MagicMock(choices=[fake_choice])
    fake_client.chat.completions.create = AsyncMock(return_value=fake_response)

    judge = OpenAIJudge(client=fake_client)
    result = await judge.score(
        {"resourceType": "Patient"},
        {"resourceType": "Patient"},
        context_notes="phone format may vary",
    )
    assert result.score == 0.92
    assert "telecom" in result.justification


async def test_openai_judge_handles_malformed_json_gracefully() -> None:
    """A garbled response yields score=0 + diagnostic justification, not a crash."""
    fake_client = MagicMock()
    fake_message = MagicMock()
    fake_message.content = "not valid json {{"
    fake_choice = MagicMock(message=fake_message)
    fake_response = MagicMock(choices=[fake_choice])
    fake_client.chat.completions.create = AsyncMock(return_value=fake_response)

    judge = OpenAIJudge(client=fake_client)
    result = await judge.score({"a": 1}, {"a": 1})
    assert result.score == 0.0
    assert "parse error" in result.justification


async def test_openai_judge_passes_context_notes_to_prompt() -> None:
    """The user payload contains the acceptable_variations field."""
    fake_client = MagicMock()
    fake_message = MagicMock()
    fake_message.content = '{"score": 1.0, "justification": "ok"}'
    fake_choice = MagicMock(message=fake_message)
    fake_response = MagicMock(choices=[fake_choice])
    fake_client.chat.completions.create = AsyncMock(return_value=fake_response)

    judge = OpenAIJudge(client=fake_client)
    await judge.score({}, {}, context_notes="UCUM units are interchangeable")

    call_kwargs = fake_client.chat.completions.create.await_args.kwargs
    user_msg = call_kwargs["messages"][1]["content"]
    assert "UCUM units are interchangeable" in user_msg
