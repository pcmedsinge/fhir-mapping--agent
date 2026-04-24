"""Eval runner: replays fixture pairs through the agent and scores conformance.

Phase 1.1: skeleton. Phase 1.3 implements:
- Loads fixtures from `fixtures/eval/` (source -> expected FHIR pairs)
- Runs each through the agent
- Scores: profile-conformance %, semantic correctness (LLM-judge), latency, $/run
- Writes results to `runs/<timestamp>.json` and a markdown summary
- CI gate fails the build if conformance regresses by >5%
"""

from pathlib import Path

FIXTURE_DIR = Path("fixtures/eval")
RUNS_DIR = Path("runs")


def main() -> int:
    """Stub eval runner. Returns 0 on success."""
    print("eval runner — Phase 1.3 will implement scoring")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
