"""Tests for the eval fixture loader."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from fhir_mapping_agent.eval.loader import (
    Fixture,
    FixtureLoadError,
    FixtureMeta,
    load_fixtures,
)

REPO_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "eval"


def _write_fixture(
    base: Path,
    fixture_id: str,
    *,
    meta_overrides: dict | None = None,
    source: dict | None = None,
    expected: dict | None = None,
) -> Path:
    """Write a minimal valid fixture directory and return its path."""
    fixture_dir = base / fixture_id
    fixture_dir.mkdir(parents=True)

    meta = {
        "fixture_id": fixture_id,
        "description": "test fixture",
        "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
        "target_resource_type": "Patient",
        "fhir_version": "4.0.1",
        "source_format": "csv_row_as_json",
        "difficulty": "easy",
        "tags": ["test"],
        "expected_outcome": "pass",
        "max_iterations": 2,
        "notes": "",
    }
    if meta_overrides:
        meta.update(meta_overrides)

    (fixture_dir / "meta.yaml").write_text(yaml.safe_dump(meta), encoding="utf-8")
    (fixture_dir / "source.json").write_text(
        json.dumps(source or {"foo": "bar"}), encoding="utf-8"
    )
    (fixture_dir / "expected.json").write_text(
        json.dumps(expected or {"resourceType": "Patient"}), encoding="utf-8"
    )
    return fixture_dir


def test_load_fixtures_reads_real_repo_fixtures() -> None:
    """The 3 fixtures we hand-wrote in fixtures/eval/ all parse cleanly."""
    fixtures = load_fixtures(REPO_FIXTURES)
    ids = [f.meta.fixture_id for f in fixtures]
    assert "patient_001_simple_csv" in ids
    assert "patient_002_with_unmapped_field" in ids
    assert "observation_001_lab_result" in ids
    # All have non-empty source + expected
    for fixture in fixtures:
        assert isinstance(fixture, Fixture)
        assert fixture.source, f"{fixture.meta.fixture_id} has empty source"
        assert fixture.expected.get("resourceType")


def test_load_fixtures_returns_sorted_by_id(tmp_path: Path) -> None:
    _write_fixture(tmp_path, "z_last")
    _write_fixture(tmp_path, "a_first")
    _write_fixture(tmp_path, "m_middle")

    fixtures = load_fixtures(tmp_path)
    assert [f.meta.fixture_id for f in fixtures] == ["a_first", "m_middle", "z_last"]


def test_tag_filter_matches_any_tag(tmp_path: Path) -> None:
    _write_fixture(tmp_path, "a", meta_overrides={"tags": ["happy-path", "patient"]})
    _write_fixture(tmp_path, "b", meta_overrides={"tags": ["lab", "observation"]})
    _write_fixture(tmp_path, "c", meta_overrides={"tags": ["edge-case"]})

    matched = load_fixtures(tmp_path, tag_filter=["lab", "edge-case"])
    assert {f.meta.fixture_id for f in matched} == {"b", "c"}


def test_meta_validation_rejects_unknown_difficulty(tmp_path: Path) -> None:
    _write_fixture(tmp_path, "bad", meta_overrides={"difficulty": "impossible"})
    with pytest.raises(FixtureLoadError, match=r"invalid meta\.yaml"):
        load_fixtures(tmp_path)


def test_missing_source_json_raises(tmp_path: Path) -> None:
    fixture_dir = _write_fixture(tmp_path, "incomplete")
    (fixture_dir / "source.json").unlink()
    with pytest.raises(FixtureLoadError, match=r"missing source\.json"):
        load_fixtures(tmp_path)


def test_invalid_json_raises(tmp_path: Path) -> None:
    fixture_dir = _write_fixture(tmp_path, "broken")
    (fixture_dir / "source.json").write_text("{not valid json", encoding="utf-8")
    with pytest.raises(FixtureLoadError, match="invalid JSON"):
        load_fixtures(tmp_path)


def test_source_must_be_object_not_array(tmp_path: Path) -> None:
    fixture_dir = _write_fixture(tmp_path, "array_source")
    (fixture_dir / "source.json").write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(FixtureLoadError, match="must be a JSON object"):
        load_fixtures(tmp_path)


def test_nonexistent_directory_raises(tmp_path: Path) -> None:
    with pytest.raises(FixtureLoadError, match="does not exist"):
        load_fixtures(tmp_path / "no_such_dir")


def test_fixture_meta_defaults() -> None:
    """FixtureMeta fills sensible defaults when optional fields are absent."""
    meta = FixtureMeta(
        fixture_id="x",
        description="y",
        target_profile="http://example.org/p",
        target_resource_type="Patient",
        source_format="csv_row_as_json",
    )
    assert meta.difficulty == "medium"
    assert meta.expected_outcome == "pass"
    assert meta.max_iterations == 3
    assert meta.tags == []
