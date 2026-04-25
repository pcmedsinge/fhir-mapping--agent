"""LLM-as-judge for semantic similarity of FHIR resources.

The judge compares the agent's output against the gold-standard ``expected``
resource and assigns a 0.0-1.0 score plus a written justification. It
accepts an optional ``context_notes`` string (typically pulled from the
fixture's meta.yaml) describing variations the judge should accept.

Two implementations:

- :class:`OpenAIJudge` — production. Single ``gpt-4o`` call, JSON mode.
- :class:`StubJudge` — for tests. Deterministic, no API call.

Both expose the same async ``score`` method.
"""

from __future__ import annotations

import json
from typing import Protocol

import structlog
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from fhir_mapping_agent.settings import settings

log = structlog.get_logger(__name__)

_JUDGE_MODEL = "gpt-4o"

_JUDGE_SYSTEM = (
    "You are a FHIR conformance expert. Compare two FHIR resources: an EXPECTED "
    "gold-standard written by a human expert, and an ACTUAL resource produced by "
    "an automated agent. Return a semantic similarity score from 0.0 to 1.0.\n\n"
    "Scoring guidance:\n"
    "- 1.0: actual is semantically equivalent to expected; any differences are "
    "harmless (array order, whitespace, optional fields the expected omitted).\n"
    "- 0.7-0.9: minor issues (wrong code system URL, missing optional MustSupport "
    "field, slightly different display text for the same code).\n"
    "- 0.4-0.6: meaningful errors (missing required fields, wrong value types, "
    "incorrect cardinality).\n"
    "- 0.0-0.3: fundamentally wrong (wrong resourceType, hallucinated data, "
    "wrong shape entirely).\n\n"
    "Be strict on FHIR semantics (codes, value types, required fields) and "
    "lenient on harmless variation. Honor the ACCEPTABLE VARIATIONS section "
    "of the context if provided.\n\n"
    'Respond ONLY with JSON: {"score": float in [0,1], "justification": str}.'
)


class JudgeResult(BaseModel):
    """Outcome of one judgment call."""

    score: float = Field(ge=0.0, le=1.0)
    justification: str


class LLMJudge(Protocol):
    async def score(
        self,
        expected: dict,
        actual: dict,
        context_notes: str = "",
    ) -> JudgeResult: ...


class StubJudge:
    """Deterministic judge for tests. Returns a fixed score, no API call."""

    def __init__(self, score: float = 1.0, justification: str = "stub") -> None:
        self._result = JudgeResult(score=score, justification=justification)

    async def score(
        self,
        expected: dict,
        actual: dict,
        context_notes: str = "",
    ) -> JudgeResult:
        return self._result


class OpenAIJudge:
    """Real judge backed by the OpenAI API. One ``gpt-4o`` call per judgment."""

    def __init__(self, client: AsyncOpenAI | None = None, model: str = _JUDGE_MODEL) -> None:
        self._client = client or AsyncOpenAI(api_key=settings.openai_api_key)
        self._model = model

    async def score(
        self,
        expected: dict,
        actual: dict,
        context_notes: str = "",
    ) -> JudgeResult:
        user_payload = {
            "expected": expected,
            "actual": actual,
            "acceptable_variations": context_notes or "(none provided)",
        }
        response = await self._client.chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system", "content": _JUDGE_SYSTEM},
                {"role": "user", "content": json.dumps(user_payload)},
            ],
            response_format={"type": "json_object"},
            temperature=0.0,
        )
        raw = response.choices[0].message.content or "{}"
        try:
            data = json.loads(raw)
            return JudgeResult.model_validate(data)
        except Exception as exc:
            log.warning("judge_parse_failed", raw=raw, error=str(exc))
            return JudgeResult(score=0.0, justification=f"judge parse error: {exc}")
