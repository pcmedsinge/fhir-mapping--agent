"""Eval runner: orchestrates fixture execution, scoring, and report rendering.

Usage::

    uv run python -m fhir_mapping_agent.eval.runner --fixtures-dir fixtures/eval

Exit codes:
    0 — all fixtures ran and threshold met
    1 — eval ran to completion but threshold NOT met (CI regression gate)
    2 — pre-flight error (HAPI unreachable, bad gold-standard fixture, etc.)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import structlog

from fhir_mapping_agent.agent import LLMClient, run_mapping
from fhir_mapping_agent.eval.judge import LLMJudge, OpenAIJudge
from fhir_mapping_agent.eval.loader import Fixture, FixtureLoadError, load_fixtures
from fhir_mapping_agent.eval.models import EvalSummary, FixtureResult
from fhir_mapping_agent.eval.report import render_results
from fhir_mapping_agent.eval.scoring import (
    conformance_passed,
    field_overlap_score,
    structural_similarity,
)
from fhir_mapping_agent.tools.validator import validate as validate_resource

log = structlog.get_logger(__name__)

DEFAULT_FIXTURES_DIR = Path("fixtures/eval")
DEFAULT_OUTPUT = Path("eval-results.json")
DEFAULT_THRESHOLD = 0.85

EXIT_OK = 0
EXIT_THRESHOLD_NOT_MET = 1
EXIT_PRE_FLIGHT_ERROR = 2


class PreFlightError(RuntimeError):
    """Raised when pre-flight checks (HAPI reachable, gold-standards valid) fail."""


async def _validate_gold_standards(fixtures: list[Fixture]) -> list[str]:
    """Return a list of error messages (empty = all gold-standards are conformant).

    Hard-fails on HAPI unreachable: an unreachable validator yields a fatal
    issue with code ``validator-unavailable`` which we surface as a pre-flight
    error so the operator starts HAPI before wasting LLM spend.
    """
    errors: list[str] = []
    for fixture in fixtures:
        report = await validate_resource(
            fixture.expected,
            fixture.meta.target_profile,
            fhir_version=fixture.meta.fhir_version,
        )
        if any(i.code == "validator-unavailable" for i in report.issues):
            errors.append(
                f"HAPI validator unreachable while checking {fixture.meta.fixture_id}; "
                "start the validator (docker compose up validator) "
                "or pass --skip-fixture-validation"
            )
            return errors  # no point checking the rest
        if not report.is_conformant:
            issue_msgs = "; ".join(
                f"{i.severity}:{i.code}:{i.message[:80]}" for i in report.issues[:3]
            )
            errors.append(
                f"gold-standard {fixture.meta.fixture_id} fails HAPI validation: {issue_msgs}"
            )
    return errors


_FIXTURE_TIMEOUT_S = 120  # per-fixture wall-clock timeout; prevents LLM stalls


async def _run_one(
    fixture: Fixture,
    judge: LLMJudge | None,
    llm: LLMClient | None,
) -> FixtureResult:
    """Execute one fixture through the agent and score the outcome."""
    start = time.perf_counter()
    error: str | None = None
    actual: dict[str, Any] = {}
    is_conformant = False
    iterations = 0
    validation_dict: dict[str, Any] | None = None

    try:
        final_state = await asyncio.wait_for(
            run_mapping(
                source_format=fixture.meta.source_format,  # type: ignore[arg-type]
                source_payload=fixture.source,
                target_profile=fixture.meta.target_profile,
                target_resource_type=fixture.meta.target_resource_type,
                fhir_version=fixture.meta.fhir_version,
                max_iterations=fixture.meta.max_iterations,
                llm=llm,
            ),
            timeout=_FIXTURE_TIMEOUT_S,
        )
        actual = final_state.get("transformed_resource") or {}
        iterations = int(final_state.get("iteration", 0))
        validation_report = final_state.get("last_validation")
        if validation_report is not None:
            validation_dict = validation_report.model_dump()
            is_conformant = bool(validation_report.is_conformant)
        if final_state.get("error"):
            error = str(final_state["error"])
    except asyncio.TimeoutError:
        log.warning(
            "fixture_timeout",
            fixture_id=fixture.meta.fixture_id,
            timeout_s=_FIXTURE_TIMEOUT_S,
        )
        error = f"timed out after {_FIXTURE_TIMEOUT_S}s"
    except Exception as exc:  # eval must not abort on a single fixture failure
        log.exception("fixture_run_failed", fixture_id=fixture.meta.fixture_id)
        error = f"agent crashed: {exc}"

    elapsed = time.perf_counter() - start

    field_score = field_overlap_score(fixture.expected, actual) if actual else 0.0
    struct_score = structural_similarity(fixture.expected, actual) if actual else 0.0
    sem_score = 0.0
    sem_just = ""
    if judge is not None and actual:
        judgment = await judge.score(fixture.expected, actual, fixture.meta.notes)
        sem_score = judgment.score
        sem_just = judgment.justification

    return FixtureResult(
        fixture_id=fixture.meta.fixture_id,
        conformance_passed=conformance_passed(validation_dict) and is_conformant,
        field_overlap=field_score,
        structural=struct_score,
        semantic_judge=sem_score,
        judge_justification=sem_just,
        latency_seconds=elapsed,
        iterations=iterations,
        total_tokens=0,  # token capture wired in Phase 1.3 LangFuse step
        error=error,
    )


async def run_eval(
    fixtures_dir: Path,
    *,
    threshold: float = DEFAULT_THRESHOLD,
    tag_filter: list[str] | None = None,
    use_llm_judge: bool = True,
    skip_fixture_validation: bool = False,
    judge: LLMJudge | None = None,
    llm: LLMClient | None = None,
    output_path: Path | None = None,
) -> EvalSummary:
    """Programmatic entry point. Returns an EvalSummary; does not exit the process.

    ``judge`` and ``llm`` overrides exist for tests so we can inject stubs.
    """
    fixtures = load_fixtures(fixtures_dir, tag_filter=tag_filter)
    if not fixtures:
        log.warning("no_fixtures_loaded", dir=str(fixtures_dir))
        return EvalSummary.from_results([], threshold)

    if not skip_fixture_validation:
        errors = await _validate_gold_standards(fixtures)
        if errors:
            for err in errors:
                log.error("gold_standard_check_failed", error=err)
            raise PreFlightError("\n".join(errors))

    active_judge: LLMJudge | None
    if judge is not None:
        active_judge = judge
    elif use_llm_judge:
        active_judge = OpenAIJudge()
    else:
        active_judge = None

    results: list[FixtureResult] = []
    for fixture in fixtures:
        result = await _run_one(fixture, active_judge, llm)
        log.info(
            "fixture_done",
            id=result.fixture_id,
            conf=result.conformance_passed,
            field=round(result.field_overlap, 2),
            sem=round(result.semantic_judge, 2),
        )
        results.append(result)
        # Incremental write: persist after every fixture so a kill/crash
        # doesn't lose completed results.
        if output_path is not None:
            partial_summary = EvalSummary.from_results(results, threshold)
            _, json_dict = render_results(partial_summary)
            output_path.write_text(json.dumps(json_dict, indent=2), encoding="utf-8")

    return EvalSummary.from_results(results, threshold)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="fhir-mapping-agent eval")
    parser.add_argument("--fixtures-dir", type=Path, default=DEFAULT_FIXTURES_DIR)
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    parser.add_argument("--tag", action="append", default=None, dest="tags")
    parser.add_argument("--no-llm-judge", action="store_true")
    parser.add_argument("--skip-fixture-validation", action="store_true")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        summary = asyncio.run(
            run_eval(
                args.fixtures_dir,
                threshold=args.threshold,
                tag_filter=args.tags,
                use_llm_judge=not args.no_llm_judge,
                skip_fixture_validation=args.skip_fixture_validation,
                output_path=args.output,
            )
        )
    except PreFlightError as exc:
        sys.stderr.write(f"\nPre-flight failed:\n{exc}\n")
        return EXIT_PRE_FLIGHT_ERROR
    except FixtureLoadError as exc:
        sys.stderr.write(f"\nFixture load error: {exc}\n")
        return EXIT_PRE_FLIGHT_ERROR

    markdown, json_dict = render_results(summary)
    sys.stdout.write(markdown + "\n")
    args.output.write_text(json.dumps(json_dict, indent=2), encoding="utf-8")
    log.info("eval_results_written", path=str(args.output))

    return EXIT_OK if summary.threshold_met else EXIT_THRESHOLD_NOT_MET


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
