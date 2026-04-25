"""Smoke tests for the FastAPI surface."""

from fastapi.testclient import TestClient

from fhir_mapping_agent import __version__
from fhir_mapping_agent.api.main import app

client = TestClient(app)


def test_health_ok() -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__


def test_map_rejects_empty_payload() -> None:
    resp = client.post(
        "/map",
        json={
            "source_format": "json",
            "source_payload": "   ",
            "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
        },
    )
    assert resp.status_code == 400


def test_map_accepts_valid_request() -> None:
    resp = client.post(
        "/map",
        json={
            "source_format": "json",
            "source_payload": '{"first": "Jane"}',
            "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
            "max_iterations": 1,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    # HAPI validator unreachable in unit tests -> non_conformant + fatal issue,
    # but the agent loop must still complete and return a transformed resource.
    assert body["target_resource_type"] == "Patient"
    assert body["transformed_resource"] is not None
    assert body["transformed_resource"]["resourceType"] == "Patient"
    assert body["iterations"] >= 1
    assert any("analyze" in line for line in body["history"])
