"""End-to-end tests for the LangGraph mapping agent (deterministic stub LLM)."""

from typing import Any

import httpx
import pytest

from fhir_mapping_agent.agent import StubLLMClient, run_mapping
from fhir_mapping_agent.agent.graph import AgentState
from fhir_mapping_agent.models import (
    FieldMapping,
    MappingSpec,
    SourceFormat,
    ValidationIssue,
    ValidationReport,
    ValidationSeverity,
)
from fhir_mapping_agent.tools import validator as validator_module


@pytest.fixture
def mock_validator(monkeypatch: pytest.MonkeyPatch):
    """Patch validator.validate to return a sequence of canned reports."""

    def _install(reports: list[ValidationReport]) -> list[dict[str, Any]]:
        calls: list[dict[str, Any]] = []
        queue = list(reports)

        async def fake_validate(resource, profile, **kwargs):
            calls.append({"resource": resource, "profile": profile, **kwargs})
            return queue.pop(0) if queue else reports[-1]

        monkeypatch.setattr(validator_module, "validate", fake_validate)
        return calls

    return _install


@pytest.mark.asyncio
async def test_graph_finalises_on_first_pass(mock_validator) -> None:
    """When validation passes, the loop stops after one iteration."""
    calls = mock_validator(
        [
            ValidationReport(
                profile="http://ex/p",
                resource_type="Patient",
                is_conformant=True,
                issues=[],
            )
        ]
    )

    final: AgentState = await run_mapping(
        source_format=SourceFormat.JSON,
        source_payload={"first": "Jane"},
        target_profile="http://ex/p",
        target_resource_type="Patient",
        max_iterations=3,
        llm=StubLLMClient(),
    )

    assert final["iteration"] == 1
    assert final["done"] is True
    assert final["last_validation"].is_conformant is True
    assert final["transformed_resource"] == {
        "resourceType": "Patient",
        "source": {"first": "Jane"},
    }
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_graph_loops_until_max_iterations(mock_validator) -> None:
    """When validation always fails, the loop respects max_iterations."""
    failing = ValidationReport(
        profile="http://ex/p",
        resource_type="Patient",
        is_conformant=False,
        issues=[
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                code="required",
                location="Patient.identifier",
                message="missing identifier",
            )
        ],
    )
    calls = mock_validator([failing, failing, failing])

    final = await run_mapping(
        source_format=SourceFormat.JSON,
        source_payload={"x": 1},
        target_profile="http://ex/p",
        target_resource_type="Patient",
        max_iterations=3,
        llm=StubLLMClient(),
    )

    assert final["iteration"] == 3
    assert final["done"] is True
    assert final["last_validation"].is_conformant is False
    assert len(calls) == 3
    # History should record reflect entries with the iteration number.
    assert any("reflect[3]" in line for line in final["history"])


@pytest.mark.asyncio
async def test_graph_handles_sandbox_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bad codegen -> sandbox error -> validate produces a fatal report; loop still terminates."""

    class BadCodegenLLM(StubLLMClient):
        async def generate_code(self, state) -> str:
            return "import os\ndef transform(p):\n    return {}\n"  # AST will reject

    # No HTTP calls should happen because resource is None -> validate_node short-circuits.
    async def fail_validate(*a, **kw):  # pragma: no cover - guard
        raise AssertionError("validator should not be called when sandbox fails")

    monkeypatch.setattr(validator_module, "validate", fail_validate)

    final = await run_mapping(
        source_format=SourceFormat.JSON,
        source_payload={"x": 1},
        target_profile="http://ex/p",
        target_resource_type="Patient",
        max_iterations=2,
        llm=BadCodegenLLM(),
    )

    assert final["transformed_resource"] is None
    assert final["last_validation"].is_conformant is False
    assert final["last_validation"].issues[0].code == "sandbox-failed"
    assert final["done"] is True


def test_stub_llm_client_shapes() -> None:
    """Sanity-check the deterministic stub used by the graph tests."""
    stub = StubLLMClient()
    state: AgentState = {
        "target_resource_type": "Observation",
        "target_profile": "http://ex/o",
        "fhir_version": "4.0.1",
    }
    import asyncio

    spec = asyncio.get_event_loop().run_until_complete(stub.propose_mapping(state))
    assert isinstance(spec, MappingSpec)
    assert spec.target_resource_type == "Observation"
    assert isinstance(spec.mappings[0], FieldMapping)
    code = asyncio.get_event_loop().run_until_complete(stub.generate_code(state))
    assert "def transform(payload):" in code
    assert "Observation" in code


# Silence unused-import warnings from static checkers.
_ = httpx
