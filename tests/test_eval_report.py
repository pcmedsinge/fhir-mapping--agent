"""Tests for eval models + report rendering."""

from __future__ import annotations

import pytest

from fhir_mapping_agent.eval.models import EvalSummary, FixtureResult
from fhir_mapping_agent.eval.report import render_results


def _result(fixture_id: str, *, passed_conf: bool = True, **overrides: float) -> FixtureResult:
    base = {
        "fixture_id": fixture_id,
        "conformance_passed": passed_conf,
        "field_overlap": 1.0,
        "structural": 1.0,
        "semantic_judge": 1.0,
        "judge_justification": "ok",
        "latency_seconds": 1.0,
        "iterations": 1,
        "total_tokens": 100,
        "error": None,
    }
    base.update(overrides)
    return FixtureResult(**base)  # type: ignore[arg-type]


# ---------- models ----------


def test_fixture_result_passed_is_false_when_error_set() -> None:
    r = _result("a", error="sandbox crashed")
    assert r.passed is False


def test_fixture_result_passed_is_false_when_not_conformant() -> None:
    r = _result("a", passed_conf=False)
    assert r.passed is False


def test_fixture_result_rejects_score_above_one() -> None:
    with pytest.raises(ValueError):
        _result("a", field_overlap=1.5)


def test_eval_summary_from_results_aggregates_correctly() -> None:
    results = [
        _result("a", field_overlap=1.0, semantic_judge=0.9, latency_seconds=2.0, total_tokens=100),
        _result("b", field_overlap=0.5, semantic_judge=0.7, latency_seconds=4.0, total_tokens=200),
        _result(
            "c",
            passed_conf=False,
            field_overlap=0.0,
            semantic_judge=0.2,
            latency_seconds=6.0,
            total_tokens=300,
        ),
    ]
    summary = EvalSummary.from_results(results, threshold=0.8)
    assert summary.total == 3
    assert summary.passed == 2
    assert abs(summary.conformance_pct - 2 / 3) < 1e-9
    assert abs(summary.avg_field_overlap - 0.5) < 1e-9
    assert abs(summary.avg_semantic - (0.9 + 0.7 + 0.2) / 3) < 1e-9
    assert abs(summary.avg_latency_seconds - 4.0) < 1e-9
    assert summary.total_tokens == 600
    assert summary.threshold == 0.8
    assert summary.threshold_met is False  # 67% < 80%


def test_eval_summary_threshold_met_when_all_pass() -> None:
    results = [_result("a"), _result("b")]
    summary = EvalSummary.from_results(results, threshold=0.85)
    assert summary.threshold_met is True
    assert summary.conformance_pct == 1.0


def test_eval_summary_empty_results_marks_threshold_unmet() -> None:
    summary = EvalSummary.from_results([], threshold=0.85)
    assert summary.total == 0
    assert summary.threshold_met is False


# ---------- report ----------


def test_render_results_includes_all_fixture_ids() -> None:
    summary = EvalSummary.from_results(
        [_result("alpha"), _result("beta"), _result("gamma")],
        threshold=0.85,
    )
    markdown, _ = render_results(summary)
    assert "alpha" in markdown
    assert "beta" in markdown
    assert "gamma" in markdown


def test_render_results_marks_threshold_pass_or_fail() -> None:
    pass_summary = EvalSummary.from_results([_result("a")], threshold=0.85)
    fail_summary = EvalSummary.from_results([_result("a", passed_conf=False)], threshold=0.85)
    pass_md, _ = render_results(pass_summary)
    fail_md, _ = render_results(fail_summary)
    assert "**PASS**" in pass_md
    assert "**FAIL**" in fail_md


def test_render_results_handles_empty_results() -> None:
    summary = EvalSummary.from_results([], threshold=0.85)
    markdown, json_dict = render_results(summary)
    assert "No fixtures ran" in markdown
    assert json_dict["total"] == 0


def test_render_results_json_dict_is_serializable() -> None:
    """The JSON dict must round-trip through json.dumps for CI consumption."""
    import json

    summary = EvalSummary.from_results([_result("a"), _result("b")], threshold=0.85)
    _, json_dict = render_results(summary)
    serialized = json.dumps(json_dict)
    reparsed = json.loads(serialized)
    assert reparsed["total"] == 2
    assert reparsed["passed"] == 2
    assert len(reparsed["results"]) == 2
