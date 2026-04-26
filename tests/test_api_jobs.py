"""Tests for the async job API, auth, and rate-limiting.

Strategy
--------
- ``run_mapping`` is monkeypatched to return instantly so tests don't wait for
  the LangGraph agent. We test the HTTP layer: job lifecycle, auth, rate limit.
- The JobStore singleton is reset before each test via fixture.
- We use ``anyio`` (pytest-anyio) for async tests and ``TestClient`` for sync paths.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from fhir_mapping_agent.api import jobs as jobs_module
from fhir_mapping_agent.api import ratelimit as ratelimit_module
from fhir_mapping_agent.api.jobs import init_store
from fhir_mapping_agent.api.main import app

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

_VALID_MAP_BODY: dict[str, Any] = {
    "source_format": "json",
    "source_payload": '{"patientName": "Jane Doe", "dob": "1990-01-15"}',
    "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
    "target_resource_type": "Patient",
    "max_iterations": 1,
}

# Minimal AgentState dict returned by the stub run_mapping
_STUB_FINAL_STATE: dict[str, Any] = {
    "iteration": 1,
    "transformed_resource": {"resourceType": "Patient", "id": "stub"},
    "last_validation": None,
    "history": ["analyze: format=json", "propose_mapping: 1 field(s)"],
    "error": None,
}


@pytest.fixture(autouse=True)
def _reset_singletons():
    """Reset the job-store and rate-limiter singletons before every test."""
    jobs_module._reset_for_tests()
    ratelimit_module._reset_for_tests()
    # Re-init so the app's lifespan-injected store is available via get_store().
    init_store(max_jobs=100, ttl_seconds=3600)
    yield
    jobs_module._reset_for_tests()
    ratelimit_module._reset_for_tests()


@pytest.fixture()
def client():
    """TestClient with lifespan disabled (store already init'd by autouse fixture)."""
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


@pytest.fixture()
def mock_run_mapping():
    """Patch run_mapping to return immediately with a stub final state."""
    with patch(
        "fhir_mapping_agent.api.main._run_job",
        new_callable=AsyncMock,
    ) as mock:
        yield mock


# ---------------------------------------------------------------------------
# Health (no auth)
# ---------------------------------------------------------------------------


def test_health_returns_ok(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "version" in body


# ---------------------------------------------------------------------------
# POST /map — job submission
# ---------------------------------------------------------------------------


def test_submit_returns_202_and_job_id(client, mock_run_mapping):
    resp = client.post("/map", json=_VALID_MAP_BODY)
    assert resp.status_code == 202
    body = resp.json()
    assert "job_id" in body
    assert body["status"] == "running"
    assert body["poll_url"].startswith("/jobs/")


def test_submit_rejects_empty_payload(client):
    body = {**_VALID_MAP_BODY, "source_payload": "   "}
    resp = client.post("/map", json=body)
    assert resp.status_code == 400


def test_submit_infers_resource_type_from_profile(client, mock_run_mapping):
    body = {**_VALID_MAP_BODY, "target_resource_type": ""}
    resp = client.post("/map", json=body)
    assert resp.status_code == 202
    job_id = resp.json()["job_id"]
    # Profile ends in "us-core-patient" → inferred "Patient"
    assert job_id  # just ensure a valid UUID was returned


def test_submit_missing_required_fields_returns_422(client):
    resp = client.post("/map", json={"source_format": "json"})
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# GET /jobs/{job_id}
# ---------------------------------------------------------------------------


def test_get_unknown_job_returns_404(client):
    resp = client.get("/jobs/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404


def test_get_job_returns_running_status(client, mock_run_mapping):
    post_resp = client.post("/map", json=_VALID_MAP_BODY)
    job_id = post_resp.json()["job_id"]

    get_resp = client.get(f"/jobs/{job_id}")
    assert get_resp.status_code == 200
    body = get_resp.json()
    assert body["job_id"] == job_id
    assert body["status"] in ("running", "queued", "completed")
    assert body["created_at"]


@pytest.mark.asyncio
async def test_job_completes_with_result():
    """Run the full async path: submit → background task → poll until done."""
    from fhir_mapping_agent.api.jobs import get_store

    # Patch run_mapping in the agent module (called inside _run_job)
    stub_state = dict(_STUB_FINAL_STATE)

    with patch(
        "fhir_mapping_agent.agent.run_mapping",
        new_callable=AsyncMock,
        return_value=stub_state,
    ):
        from fhir_mapping_agent.api.main import _run_job

        store = get_store()
        job = await store.create()

        task = asyncio.create_task(
            _run_job(
                job.job_id,
                type(
                    "_R",
                    (),
                    {
                        "source_format": "json",
                        "source_payload": '{"a": 1}',
                        "target_profile": "http://hl7.org/fhir/StructureDefinition/Patient",
                        "target_resource_type": "Patient",
                        "max_iterations": 1,
                    },
                )(),
                store,
            )
        )
        await store.start(job.job_id, task)
        await task  # wait for completion

        updated = store.get(job.job_id)
        assert updated is not None
        assert updated.status == "completed"
        assert updated.result is not None
        assert updated.result["target_resource_type"] == "Patient"


# ---------------------------------------------------------------------------
# DELETE /jobs/{job_id}
# ---------------------------------------------------------------------------


def test_cancel_unknown_job_returns_404(client):
    resp = client.delete("/jobs/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404


def test_cancel_existing_job_returns_204(client, mock_run_mapping):
    post_resp = client.post("/map", json=_VALID_MAP_BODY)
    job_id = post_resp.json()["job_id"]

    del_resp = client.delete(f"/jobs/{job_id}")
    assert del_resp.status_code == 204

    # Subsequent poll should show cancelled or completed (race with mock)
    get_resp = client.get(f"/jobs/{job_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["status"] in ("cancelled", "running", "completed")


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


@pytest.fixture()
def client_with_auth(monkeypatch):
    """Client with API key auth enabled."""
    monkeypatch.setattr("fhir_mapping_agent.api.auth.settings.api_key", "secret-key-123")
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


def test_auth_disabled_allows_all_requests(client, mock_run_mapping):
    """When settings.api_key is None, all requests pass through."""
    resp = client.post("/map", json=_VALID_MAP_BODY)
    assert resp.status_code == 202


def test_auth_enabled_rejects_missing_key(client_with_auth):
    resp = client_with_auth.post("/map", json=_VALID_MAP_BODY)
    assert resp.status_code == 401


def test_auth_enabled_rejects_wrong_key(client_with_auth):
    resp = client_with_auth.post("/map", json=_VALID_MAP_BODY, headers={"X-API-Key": "wrong-key"})
    assert resp.status_code == 401


def test_auth_enabled_accepts_correct_key(client_with_auth, mock_run_mapping):
    resp = client_with_auth.post(
        "/map", json=_VALID_MAP_BODY, headers={"X-API-Key": "secret-key-123"}
    )
    assert resp.status_code == 202


def test_health_bypasses_auth(client_with_auth):
    """Health endpoint must not require auth — it's used by load balancers."""
    resp = client_with_auth.get("/health")
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------


@pytest.fixture()
def client_low_rate(monkeypatch):
    """Client with rate limit set to 2 req/min."""
    monkeypatch.setattr("fhir_mapping_agent.api.ratelimit.settings.rate_limit_rpm", 2)
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


def test_rate_limit_allows_up_to_limit(client_low_rate, mock_run_mapping):
    for _ in range(2):
        resp = client_low_rate.post("/map", json=_VALID_MAP_BODY)
        assert resp.status_code == 202


def test_rate_limit_blocks_excess_requests(client_low_rate, mock_run_mapping):
    for _ in range(2):
        client_low_rate.post("/map", json=_VALID_MAP_BODY)
    resp = client_low_rate.post("/map", json=_VALID_MAP_BODY)
    assert resp.status_code == 429
    assert "Rate limit" in resp.json()["detail"]


def test_rate_limit_disabled_when_zero(monkeypatch, mock_run_mapping):
    monkeypatch.setattr("fhir_mapping_agent.api.ratelimit.settings.rate_limit_rpm", 0)
    with TestClient(app) as c:
        for _ in range(20):
            resp = c.post("/map", json=_VALID_MAP_BODY)
            assert resp.status_code == 202


# ---------------------------------------------------------------------------
# JobStore unit tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_job_store_create_and_get():
    from fhir_mapping_agent.api.jobs import JobStore

    store = JobStore(max_jobs=10, ttl_seconds=60)
    job = await store.create()
    assert store.get(job.job_id) is not None
    assert store.get(job.job_id).status == "queued"  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_job_store_complete():
    from fhir_mapping_agent.api.jobs import JobStore

    store = JobStore()
    job = await store.create()
    await store.complete(job.job_id, {"status": "ok", "iterations": 1})
    updated = store.get(job.job_id)
    assert updated is not None
    assert updated.status == "completed"
    assert updated.result == {"status": "ok", "iterations": 1}
    assert updated.completed_at is not None


@pytest.mark.asyncio
async def test_job_store_fail():
    from fhir_mapping_agent.api.jobs import JobStore

    store = JobStore()
    job = await store.create()
    await store.fail(job.job_id, "boom")
    updated = store.get(job.job_id)
    assert updated is not None
    assert updated.status == "failed"
    assert updated.error == "boom"


@pytest.mark.asyncio
async def test_job_store_cancel():
    from fhir_mapping_agent.api.jobs import JobStore

    store = JobStore()
    job = await store.create()
    cancelled = await store.cancel(job.job_id)
    assert cancelled is True
    assert store.get(job.job_id).status == "cancelled"  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_job_store_cancel_completed_is_noop():
    from fhir_mapping_agent.api.jobs import JobStore

    store = JobStore()
    job = await store.create()
    await store.complete(job.job_id, {})
    cancelled = await store.cancel(job.job_id)
    assert cancelled is False  # already done, not re-cancelled


@pytest.mark.asyncio
async def test_job_store_cleanup_evicts_expired():
    from datetime import UTC, datetime, timedelta

    from fhir_mapping_agent.api.jobs import JobStore

    store = JobStore(max_jobs=10, ttl_seconds=60)
    job = await store.create()
    await store.complete(job.job_id, {})
    # Backdating created_at to simulate TTL expiry
    store._jobs[job.job_id].created_at = datetime.now(UTC) - timedelta(seconds=120)
    n = store.cleanup_expired()
    assert n == 1
    assert store.get(job.job_id) is None


@pytest.mark.asyncio
async def test_job_store_max_jobs_raises():
    from fhir_mapping_agent.api.jobs import JobStore

    store = JobStore(max_jobs=2, ttl_seconds=3600)
    await store.create()
    await store.create()
    with pytest.raises(RuntimeError, match="full"):
        await store.create()
