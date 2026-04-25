"""Pydantic models for the eval harness — the data shapes that flow between
loader, runner, scoring, judge, and report.

Kept in one small module to prevent circular imports as the harness grows.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class FixtureResult(BaseModel):
    """Per-fixture outcome of one eval run."""

    fixture_id: str
    conformance_passed: bool
    field_overlap: float = Field(ge=0.0, le=1.0)
    structural: float = Field(ge=0.0, le=1.0)
    semantic_judge: float = Field(default=0.0, ge=0.0, le=1.0)
    judge_justification: str = ""
    latency_seconds: float = Field(ge=0.0)
    iterations: int = Field(ge=0)
    total_tokens: int = Field(default=0, ge=0)
    error: str | None = None

    @property
    def passed(self) -> bool:
        """True if conformance check passed and no run-time error occurred."""
        return self.conformance_passed and self.error is None


class EvalSummary(BaseModel):
    """Aggregate outcome across all fixtures in one eval run."""

    total: int = Field(ge=0)
    passed: int = Field(ge=0)
    conformance_pct: float = Field(ge=0.0, le=1.0)
    avg_field_overlap: float = Field(ge=0.0, le=1.0)
    avg_structural: float = Field(ge=0.0, le=1.0)
    avg_semantic: float = Field(ge=0.0, le=1.0)
    avg_latency_seconds: float = Field(ge=0.0)
    total_tokens: int = Field(ge=0)
    threshold: float = Field(ge=0.0, le=1.0)
    threshold_met: bool
    results: list[FixtureResult] = Field(default_factory=list)

    @classmethod
    def from_results(
        cls,
        results: list[FixtureResult],
        threshold: float,
    ) -> EvalSummary:
        """Aggregate per-fixture results into a summary."""
        total = len(results)
        if total == 0:
            return cls(
                total=0,
                passed=0,
                conformance_pct=0.0,
                avg_field_overlap=0.0,
                avg_structural=0.0,
                avg_semantic=0.0,
                avg_latency_seconds=0.0,
                total_tokens=0,
                threshold=threshold,
                threshold_met=False,
                results=[],
            )
        passed = sum(1 for r in results if r.passed)
        conformance_pct = passed / total
        return cls(
            total=total,
            passed=passed,
            conformance_pct=conformance_pct,
            avg_field_overlap=sum(r.field_overlap for r in results) / total,
            avg_structural=sum(r.structural for r in results) / total,
            avg_semantic=sum(r.semantic_judge for r in results) / total,
            avg_latency_seconds=sum(r.latency_seconds for r in results) / total,
            total_tokens=sum(r.total_tokens for r in results),
            threshold=threshold,
            threshold_met=conformance_pct >= threshold,
            results=results,
        )
