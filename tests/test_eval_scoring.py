"""Tests for eval scoring functions."""

from __future__ import annotations

from fhir_mapping_agent.eval.scoring import (
    conformance_passed,
    field_overlap_score,
    structural_similarity,
)

# ---------- conformance_passed ----------


def test_conformance_passed_true_when_flag_set() -> None:
    assert conformance_passed({"is_conformant": True, "issues": []}) is True


def test_conformance_passed_false_when_flag_unset() -> None:
    assert conformance_passed({"is_conformant": False, "issues": [{}]}) is False


def test_conformance_passed_false_for_none_or_empty() -> None:
    assert conformance_passed(None) is False
    assert conformance_passed({}) is False


# ---------- field_overlap_score ----------


def test_field_overlap_identical_dicts_score_1() -> None:
    res = {"resourceType": "Patient", "name": [{"family": "Smith"}]}
    assert field_overlap_score(res, res) == 1.0


def test_field_overlap_missing_half_scores_half() -> None:
    expected = {"a": 1, "b": 2}
    actual = {"a": 1}
    assert field_overlap_score(expected, actual) == 0.5


def test_field_overlap_value_mismatch_does_not_count() -> None:
    expected = {"gender": "female", "birthDate": "1985-01-15"}
    actual = {"gender": "F", "birthDate": "1985-01-15"}  # gender wrong
    assert field_overlap_score(expected, actual) == 0.5


def test_field_overlap_string_vs_number_is_mismatch() -> None:
    """FHIR cares whether valueQuantity.value is a number, not a string."""
    expected = {"valueQuantity": {"value": 6.8}}
    actual = {"valueQuantity": {"value": "6.8"}}
    assert field_overlap_score(expected, actual) == 0.0


def test_field_overlap_int_vs_float_is_match() -> None:
    """JSON parsers may yield either int or float; we accept both."""
    expected = {"valueQuantity": {"value": 7}}
    actual = {"valueQuantity": {"value": 7.0}}
    assert field_overlap_score(expected, actual) == 1.0


def test_field_overlap_extra_actual_fields_not_penalized() -> None:
    expected = {"a": 1}
    actual = {"a": 1, "b": 2, "c": 3}
    assert field_overlap_score(expected, actual) == 1.0


def test_field_overlap_nested_list_of_objects() -> None:
    expected = {"name": [{"family": "Smith", "given": ["Jane"]}]}
    actual = {"name": [{"family": "Smith", "given": ["Jane"]}]}
    assert field_overlap_score(expected, actual) == 1.0


def test_field_overlap_empty_expected_returns_1() -> None:
    assert field_overlap_score({}, {"anything": 1}) == 1.0


# ---------- structural_similarity ----------


def test_structural_similarity_same_shape_score_1() -> None:
    expected = {"name": [{"family": "Smith"}]}
    actual = {"name": [{"family": "Doe"}]}  # different value, same shape
    assert structural_similarity(expected, actual) == 1.0


def test_structural_similarity_scalar_vs_array_mismatch() -> None:
    """The 'agent produced wrong FHIR shape' failure mode."""
    expected = {"name": [{"family": "Smith", "given": ["Jane"]}]}
    actual = {"name": "Smith"}
    score = structural_similarity(expected, actual)
    assert 0.0 <= score < 0.5


def test_structural_similarity_disjoint_paths_score_low() -> None:
    expected = {"a": 1, "b": 2}
    actual = {"x": 1, "y": 2}
    assert structural_similarity(expected, actual) == 0.0


def test_structural_similarity_partial_overlap() -> None:
    expected = {"a": 1, "b": 2, "c": 3}
    actual = {"a": 1, "b": 2}
    # 2 shared / 3 union
    assert abs(structural_similarity(expected, actual) - (2 / 3)) < 1e-9


def test_structural_similarity_both_empty_score_1() -> None:
    assert structural_similarity({}, {}) == 1.0
