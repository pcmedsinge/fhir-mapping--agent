"""Scoring functions for the eval harness.

All functions here are pure (no I/O, no LLM, no global state). They take
plain dicts in and return numbers / bools out. That makes them trivial to
unit-test and cheap to call.

There are three metrics:

- ``conformance_passed`` — did HAPI validate the actual resource? (binary)
- ``field_overlap_score`` — fraction of expected leaf fields present with
  matching values in the actual resource. Cheap proxy for correctness.
- ``structural_similarity`` — Jaccard similarity over key paths only
  (values ignored). Catches "agent picked the wrong FHIR shape" failures.

These are *not* the source of truth on quality. The LLM-judge in
``judge.py`` provides the final semantic score. The metrics here exist so
we can spot specific failure modes without paying for a model call.
"""

from __future__ import annotations

from typing import Any


def conformance_passed(validation_report: dict | None) -> bool:
    """Return True if HAPI marked the resource conformant.

    ``validation_report`` is the dict form of ``ValidationReport`` produced by
    the agent. Missing or malformed report counts as failure.
    """
    if not validation_report:
        return False
    return bool(validation_report.get("is_conformant", False))


def _flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    """Flatten a nested dict/list into ``{dotted.path: leaf_value}``.

    Lists use ``[i]`` indexing. Leaf values include scalars, ``None``, and
    empty containers. Order of keys is not guaranteed.
    """
    out: dict[str, Any] = {}
    if isinstance(value, dict):
        if not value:
            out[prefix or "."] = {}
            return out
        for key, child in value.items():
            child_prefix = f"{prefix}.{key}" if prefix else key
            out.update(_flatten(child, child_prefix))
    elif isinstance(value, list):
        if not value:
            out[prefix or "."] = []
            return out
        for idx, child in enumerate(value):
            out.update(_flatten(child, f"{prefix}[{idx}]"))
    else:
        out[prefix or "."] = value
    return out


def _values_equal(expected: Any, actual: Any) -> bool:
    """Strict equality with one concession: numeric type promotion.

    ``1`` (int) vs ``1.0`` (float) is treated equal because JSON parsing
    can yield either. Strings vs numbers are NOT equal — FHIR cares whether
    ``valueQuantity.value`` is a number, not a string.
    """
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected is actual
    if isinstance(expected, int | float) and isinstance(actual, int | float):
        return float(expected) == float(actual)
    return expected == actual


def field_overlap_score(expected: dict, actual: dict) -> float:
    """Fraction of expected leaf fields present in actual with matching value.

    Returns 1.0 if expected has no leaves (degenerate case).
    Extra fields in ``actual`` are not penalized — that's the LLM-judge's
    job, since extras can be defensible (e.g., optional MustSupport).
    """
    if not expected:
        return 1.0
    expected_leaves = _flatten(expected)
    if not expected_leaves:
        return 1.0
    actual_leaves = _flatten(actual)
    matches = 0
    for path, expected_value in expected_leaves.items():
        if path in actual_leaves and _values_equal(expected_value, actual_leaves[path]):
            matches += 1
    return matches / len(expected_leaves)


def structural_similarity(expected: dict, actual: dict) -> float:
    """Jaccard similarity over the *paths* of two resources, values ignored.

    Detects "wrong shape" failures (e.g., scalar where an array of objects
    was expected) independently of value correctness. Returns 1.0 if both
    resources are empty.
    """
    expected_paths = set(_flatten(expected).keys())
    actual_paths = set(_flatten(actual).keys())
    if not expected_paths and not actual_paths:
        return 1.0
    union = expected_paths | actual_paths
    intersection = expected_paths & actual_paths
    return len(intersection) / len(union)
