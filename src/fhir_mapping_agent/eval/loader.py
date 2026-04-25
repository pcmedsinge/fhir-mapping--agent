"""Fixture loader for the eval harness.

A fixture is a directory containing three files:
- ``source.json`` — input data the agent receives
- ``expected.json`` — gold-standard FHIR resource a human expert wrote
- ``meta.yaml`` — metadata (target profile, tags, difficulty, etc.)

This module is pure I/O: no LLM calls, no HAPI calls, no agent invocation.
That keeps it cheap to test and import.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

SourceFormat = Literal["csv_row_as_json", "hl7v2", "proprietary_json"]
Difficulty = Literal["easy", "medium", "hard"]
ExpectedOutcome = Literal["pass", "pass-with-warnings", "requires-extension", "should-fail"]


class FixtureMeta(BaseModel):
    """Parsed meta.yaml contents. Mirrors the schema agreed for fixtures."""

    fixture_id: str
    description: str
    target_profile: str
    target_resource_type: str
    fhir_version: str = "4.0.1"
    source_format: SourceFormat
    difficulty: Difficulty = "medium"
    tags: list[str] = Field(default_factory=list)
    expected_outcome: ExpectedOutcome = "pass"
    max_iterations: int = Field(default=3, ge=1, le=10)
    notes: str = ""


class Fixture(BaseModel):
    """A loaded fixture: metadata + source payload + expected resource."""

    path: Path
    meta: FixtureMeta
    source: dict
    expected: dict

    model_config = {"arbitrary_types_allowed": True}


class FixtureLoadError(Exception):
    """Raised when a fixture directory is malformed."""


def _load_one(fixture_dir: Path) -> Fixture:
    """Load a single fixture directory. Raises FixtureLoadError on any problem."""
    meta_path = fixture_dir / "meta.yaml"
    source_path = fixture_dir / "source.json"
    expected_path = fixture_dir / "expected.json"

    for required in (meta_path, source_path, expected_path):
        if not required.is_file():
            raise FixtureLoadError(f"missing {required.name} in {fixture_dir}")

    try:
        meta_raw = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
        meta = FixtureMeta.model_validate(meta_raw)
    except Exception as exc:
        raise FixtureLoadError(f"invalid meta.yaml in {fixture_dir}: {exc}") from exc

    try:
        source = json.loads(source_path.read_text(encoding="utf-8"))
        expected = json.loads(expected_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise FixtureLoadError(f"invalid JSON in {fixture_dir}: {exc}") from exc

    if not isinstance(source, dict):
        raise FixtureLoadError(f"source.json in {fixture_dir} must be a JSON object")
    if not isinstance(expected, dict):
        raise FixtureLoadError(f"expected.json in {fixture_dir} must be a JSON object")

    return Fixture(path=fixture_dir, meta=meta, source=source, expected=expected)


def load_fixtures(
    directory: Path,
    tag_filter: list[str] | None = None,
) -> list[Fixture]:
    """Load all fixtures under *directory*, optionally filtering by tag.

    A fixture matches the filter if it carries *any* of the requested tags.
    Returned list is sorted by ``fixture_id`` for stable ordering across runs.
    """
    if not directory.is_dir():
        raise FixtureLoadError(f"fixtures directory does not exist: {directory}")

    fixtures: list[Fixture] = []
    for child in sorted(directory.iterdir()):
        if not child.is_dir():
            continue
        fixtures.append(_load_one(child))

    if tag_filter:
        wanted = set(tag_filter)
        fixtures = [f for f in fixtures if wanted.intersection(f.meta.tags)]

    fixtures.sort(key=lambda f: f.meta.fixture_id)
    return fixtures
