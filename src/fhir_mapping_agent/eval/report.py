"""Render eval results to a human-readable Markdown table and a CI-friendly JSON dict."""

from __future__ import annotations

from fhir_mapping_agent.eval.models import EvalSummary, FixtureResult

_HEADER = (
    "| Fixture | Conf | Field | Struct | Sem | Iter | Time | Status |\n"
    "|---|---|---|---|---|---|---|---|"
)


def _row(result: FixtureResult) -> str:
    conf = "OK" if result.conformance_passed else "FAIL"
    status = "PASS" if result.passed else "FAIL"
    return (
        f"| {result.fixture_id} | {conf} | {result.field_overlap:.2f} | "
        f"{result.structural:.2f} | {result.semantic_judge:.2f} | "
        f"{result.iterations} | {result.latency_seconds:.1f}s | {status} |"
    )


def render_results(summary: EvalSummary) -> tuple[str, dict]:
    """Return (markdown_string, json_dict).

    The JSON dict is what CI consumes to decide pass/fail and to publish
    historical trends. The Markdown is for humans reading the run output
    in the terminal or in a PR comment.
    """
    if summary.total == 0:
        markdown = "## Eval Results\n\nNo fixtures ran.\n"
        return markdown, summary.model_dump(mode="json")

    rows = [_row(r) for r in summary.results]
    threshold_status = "PASS" if summary.threshold_met else "FAIL"

    markdown = (
        "## Eval Results\n\n"
        f"{_HEADER}\n"
        + "\n".join(rows)
        + "\n\n"
        + "### Summary\n\n"
        + f"- **Fixtures**: {summary.passed}/{summary.total} passed "
        f"({summary.conformance_pct * 100:.1f}%)\n"
        + f"- **Threshold**: {summary.threshold * 100:.0f}% — **{threshold_status}**\n"
        + f"- **Avg field overlap**: {summary.avg_field_overlap:.2f}\n"
        + f"- **Avg structural similarity**: {summary.avg_structural:.2f}\n"
        + f"- **Avg semantic (judge)**: {summary.avg_semantic:.2f}\n"
        + f"- **Avg latency**: {summary.avg_latency_seconds:.2f}s\n"
        + f"- **Total tokens**: {summary.total_tokens:,}\n"
    )
    return markdown, summary.model_dump(mode="json")
