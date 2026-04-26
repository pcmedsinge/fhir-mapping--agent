"""Smoke tests for the FastAPI surface."""

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from fhir_mapping_agent import __version__
from fhir_mapping_agent.api import jobs as jobs_module
from fhir_mapping_agent.api import ratelimit as ratelimit_module
from fhir_mapping_agent.api.jobs import init_store
from fhir_mapping_agent.api.main import app


@pytest.fixture(autouse=True)
def _reset_singletons():
    jobs_module._reset_for_tests()
    ratelimit_module._reset_for_tests()
    init_store(max_jobs=100, ttl_seconds=3600)
    yield
    jobs_module._reset_for_tests()
    ratelimit_module._reset_for_tests()


@pytest.fixture()
def client():
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


def test_health_ok(client) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__


def test_map_rejects_empty_payload(client) -> None:
    resp = client.post(
        "/map",
        json={
            "source_format": "json",
            "source_payload": "   ",
            "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
        },
    )
    assert resp.status_code == 400


def test_map_submit_returns_job_id(client) -> None:
    """POST /map returns 202 + job_id immediately (async job pattern)."""
    with patch("fhir_mapping_agent.api.main._run_job", new_callable=AsyncMock):
        resp = client.post(
            "/map",
            json={
                "source_format": "json",
                "source_payload": '{"first": "Jane"}',
                "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
                "max_iterations": 1,
            },
        )
    assert resp.status_code == 202
    body = resp.json()
    assert "job_id" in body
    assert body["status"] == "running"
    assert body["poll_url"].startswith("/jobs/")
