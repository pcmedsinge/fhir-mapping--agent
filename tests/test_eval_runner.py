"""Tests for the eval runner orchestrator.

These tests inject stubs for the agent (via ``llm`` parameter) and patch
the validator so no real HAPI / OpenAI calls happen.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from fhir_mapping_agent.eval import runner as runner_module
from fhir_mapping_agent.eval.judge import StubJudge
from fhir_mapping_agent.eval.runner import (
    EXIT_OK,
    EXIT_PRE_FLIGHT_ERROR,
    EXIT_THRESHOLD_NOT_MET,
    PreFlightError,
    main,
    run_eval,
)
from fhir_mapping_agent.models import ValidationIssue, ValidationReport, ValidationSeverity

REPO_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "eval"


def _conformant_report() -> ValidationReport:
    return ValidationReport(
        profile="http://ex/p",
        resource_type="Patient",
        is_conformant=True,
        issues=[],
    )


def _validator_unavailable_report() -> ValidationReport:
    return ValidationReport(
        profile="http://ex/p",
        resource_type="Patient",
        is_conformant=False,
        issues=[
            ValidationIssue(
                severity=ValidationSeverity.FATAL,
                code="validator-unavailable",
                location=None,
                message="connection refused",
            )
        ],
    )


def _gold_standard_invalid_report() -> ValidationReport:
    return ValidationReport(
        profile="http://ex/p",
        resource_type="Patient",
        is_conformant=False,
        issues=[
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                code="missing-required",
                location="Patient.name",
                message="missing required element",
            )
        ],
    )


def _patch_validate(monkeypatch: pytest.MonkeyPatch, report: ValidationReport) -> None:
    async def fake_validate(resource: dict[str, Any], profile: str, **kwargs: Any) -> ValidationReport:
        return report

    monkeypatch.setattr(runner_module, "validate_resource", fake_validate)


def _patch_run_mapping(
    monkeypatch: pytest.MonkeyPatch,
    *,
    transformed: dict | None,
    is_conformant: bool = True,
) -> None:
    async def fake_run_mapping(**kwargs: Any) -> dict[str, Any]:
        return {
            "transformed_resource": transformed,
            "iteration": 1,
            "last_validation": ValidationReport(
                profile=kwargs["target_profile"],
                resource_type=kwargs["target_resource_type"],
                is_conformant=is_conformant,
                issues=[],
            ),
            "history": [],
            "done": True,
        }

    monkeypatch.setattr(runner_module, "run_mapping", fake_run_mapping)


# ---------- pre-flight gate ----------


async def test_preflight_aborts_on_hapi_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_validate(monkeypatch, _validator_unavailable_report())
    with pytest.raises(PreFlightError, match="HAPI validator unreachable"):
        await run_eval(REPO_FIXTURES, judge=StubJudge())


async def test_preflight_aborts_on_invalid_gold_standard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_validate(monkeypatch, _gold_standard_invalid_report())
    with pytest.raises(PreFlightError, match="gold-standard"):
        await run_eval(REPO_FIXTURES, judge=StubJudge())


async def test_skip_fixture_validation_bypasses_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_validate(monkeypatch, _validator_unavailable_report())
    _patch_run_mapping(
        monkeypatch, transformed={"resourceType": "Patient"}, is_conformant=True
    )
    summary = await run_eval(
        REPO_FIXTURES,
        skip_fixture_validation=True,
        judge=StubJudge(score=1.0),
    )
    assert summary.total == 3


# ---------- happy path ----------


async def test_run_eval_happy_path_meets_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_validate(monkeypatch, _conformant_report())
    _patch_run_mapping(
        monkeypatch,
        transformed={"resourceType": "Patient", "id": "x"},
        is_conformant=True,
    )
    summary = await run_eval(
        REPO_FIXTURES,
        threshold=0.85,
        judge=StubJudge(score=0.9, justification="ok"),
    )
    assert summary.total == 3
    assert summary.passed == 3
    assert summary.threshold_met is True
    assert all(r.semantic_judge == 0.9 for r in summary.results)


async def test_run_eval_below_threshold_returns_unmet(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_validate(monkeypatch, _conformant_report())
    _patch_run_mapping(
        monkeypatch, transformed={"resourceType": "Patient"}, is_conformant=False
    )
    summary = await run_eval(
        REPO_FIXTURES,
        threshold=0.85,
        judge=StubJudge(),
    )
    assert summary.passed == 0
    assert summary.threshold_met is False


# ---------- single-fixture failure isolation ----------


async def test_agent_crash_captured_as_error_not_aborted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_validate(monkeypatch, _conformant_report())

    async def crashing_run_mapping(**kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("simulated agent crash")

    monkeypatch.setattr(runner_module, "run_mapping", crashing_run_mapping)

    summary = await run_eval(REPO_FIXTURES, judge=StubJudge())
    assert summary.total == 3
    assert all(r.error and "simulated agent crash" in r.error for r in summary.results)
    assert summary.passed == 0


# ---------- judge toggle ----------


async def test_no_llm_judge_skips_judge_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_validate(monkeypatch, _conformant_report())
    _patch_run_mapping(
        monkeypatch, transformed={"resourceType": "Patient"}, is_conformant=True
    )
    summary = await run_eval(
        REPO_FIXTURES,
        use_llm_judge=False,
        judge=None,
    )
    # judge=None and use_llm_judge=False => semantic_judge stays 0.0
    assert all(r.semantic_judge == 0.0 for r in summary.results)


# ---------- main() exit codes ----------


def test_main_exits_zero_on_pass(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_validate(monkeypatch, _conformant_report())
    _patch_run_mapping(
        monkeypatch, transformed={"resourceType": "Patient"}, is_conformant=True
    )
    # Force-disable LLM judge to avoid OpenAI client construction
    output = tmp_path / "out.json"
    code = main(
        [
            "--fixtures-dir",
            str(REPO_FIXTURES),
            "--no-llm-judge",
            "--output",
            str(output),
            "--threshold",
            "0.85",
        ]
    )
    assert code == EXIT_OK
    assert output.is_file()
    text = output.read_text()
    assert '"threshold_met": true' in text


def test_main_exits_one_on_threshold_not_met(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_validate(monkeypatch, _conformant_report())
    _patch_run_mapping(
        monkeypatch, transformed={"resourceType": "Patient"}, is_conformant=False
    )
    output = tmp_path / "out.json"
    code = main(
        [
            "--fixtures-dir",
            str(REPO_FIXTURES),
            "--no-llm-judge",
            "--output",
            str(output),
            "--threshold",
            "0.85",
        ]
    )
    assert code == EXIT_THRESHOLD_NOT_MET


def test_main_exits_two_on_preflight_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_validate(monkeypatch, _validator_unavailable_report())
    output = tmp_path / "out.json"
    code = main(
        [
            "--fixtures-dir",
            str(REPO_FIXTURES),
            "--no-llm-judge",
            "--output",
            str(output),
        ]
    )
    assert code == EXIT_PRE_FLIGHT_ERROR
