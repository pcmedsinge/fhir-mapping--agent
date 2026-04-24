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
        },
    )
    assert resp.status_code == 202
    assert resp.json()["status"] == "accepted"
