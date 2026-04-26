"""FastAPI entrypoint for the FHIR Mapping Agent.

Endpoint overview
-----------------
GET  /health          — liveness probe (no auth)
POST /map             — submit a mapping job; returns job_id immediately (HTTP 202)
GET  /jobs/{job_id}   — poll job status / retrieve result
DELETE /jobs/{job_id} — cancel a queued or running job
POST /validate        — validate a FHIR resource against a profile (synchronous)

Auth
----
Set the ``API_KEY`` environment variable to enable X-API-Key header auth.
Leave unset for local dev (auth disabled).

Rate limiting
-------------
Sliding-window: ``RATE_LIMIT_RPM`` requests/minute per key (default 60).
Set to 0 to disable.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any

import structlog
from fastapi import Depends, FastAPI, HTTPException, status
from pydantic import BaseModel, Field

from fhir_mapping_agent import __version__
from fhir_mapping_agent.api.auth import require_api_key
from fhir_mapping_agent.api.jobs import JobRecord, JobStore, get_store, init_store
from fhir_mapping_agent.api.ratelimit import check_rate_limit
from fhir_mapping_agent.models import SourceFormat
from fhir_mapping_agent.settings import settings

log = structlog.get_logger()

# Combine auth + rate-limit into a single reusable dependency list.
_protected = [Depends(require_api_key), Depends(check_rate_limit)]


# ---------------------------------------------------------------------------
# Lifespan — init / teardown
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(_app: FastAPI):
    store = init_store(
        max_jobs=settings.job_store_max,
        ttl_seconds=settings.job_store_ttl_seconds,
    )
    # Background cleanup task — evicts expired jobs every 5 minutes.
    cleanup_task = asyncio.create_task(_cleanup_loop(store))
    log.info("startup", env=settings.app_env, version=__version__)
    yield
    cleanup_task.cancel()
    log.info("shutdown")


async def _cleanup_loop(store: JobStore) -> None:
    while True:
        await asyncio.sleep(300)  # every 5 min
        n = store.cleanup_expired()
        if n:
            log.debug("job_cleanup", evicted=n)


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="FHIR Mapping Agent",
    description=(
        "Autonomous LLM agent that maps healthcare data into conformant FHIR resources. "
        "Submit a mapping job via POST /map, then poll GET /jobs/{job_id} for the result."
    ),
    version=__version__,
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    status: str
    version: str
    env: str


class MapRequest(BaseModel):
    source_format: SourceFormat
    source_payload: str = Field(
        description="Raw source data (HL7v2 message, CSV row, JSON string, etc.)"
    )
    target_profile: str = Field(
        description="Canonical URL of the target FHIR StructureDefinition",
        examples=["http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient"],
    )
    target_resource_type: str = Field(
        default="",
        description=(
            "FHIR resource type (e.g. 'Patient'). Inferred from the profile URL when omitted."
        ),
    )
    max_iterations: int = Field(default=5, ge=1, le=20)


class JobSubmitResponse(BaseModel):
    job_id: str
    status: str
    poll_url: str = Field(description="URL to poll for job status")


class MapResult(BaseModel):
    """Serialised result stored on a completed job."""

    status: str
    iterations: int
    is_conformant: bool
    target_resource_type: str
    transformed_resource: dict[str, Any] | None = None
    validation: dict[str, Any] | None = None
    history: list[str] = Field(default_factory=list)
    error: str | None = None


class JobResponse(BaseModel):
    job_id: str
    status: str
    created_at: str
    started_at: str | None = None
    completed_at: str | None = None
    result: MapResult | None = None
    error: str | None = None


class ValidateRequest(BaseModel):
    resource: dict[str, Any]
    profile: str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _infer_resource_type(profile: str, explicit: str) -> str:
    """Return the explicit type if given, otherwise best-effort from the profile URL."""
    if explicit:
        return explicit
    # e.g. "…/us-core-patient" → last hyphen-segment → title-case → "Patient"
    return profile.rsplit("/", 1)[-1].split("-")[-1].title() or "Patient"


def _job_to_response(job: JobRecord) -> JobResponse:
    result: MapResult | None = None
    if job.result is not None:
        result = MapResult(**job.result)
    return JobResponse(
        job_id=job.job_id,
        status=job.status,
        created_at=job.created_at.isoformat(),
        started_at=job.started_at.isoformat() if job.started_at else None,
        completed_at=job.completed_at.isoformat() if job.completed_at else None,
        result=result,
        error=job.error,
    )


async def _run_job(job_id: str, req: MapRequest, store: JobStore) -> None:
    """Background task: run the agent and update the job record."""
    from fhir_mapping_agent.agent import run_mapping

    target_type = _infer_resource_type(req.target_profile, req.target_resource_type)
    try:
        final = await run_mapping(
            source_format=req.source_format,
            source_payload=req.source_payload,
            target_profile=req.target_profile,
            target_resource_type=target_type,
            max_iterations=req.max_iterations,
        )
        report = final.get("last_validation")
        result = MapResult(
            status="ok" if (report and report.is_conformant) else "non_conformant",
            iterations=int(final.get("iteration", 0)),
            is_conformant=bool(report and report.is_conformant),
            target_resource_type=target_type,
            transformed_resource=final.get("transformed_resource"),
            validation=report.model_dump() if report else None,
            history=list(final.get("history", [])),
            error=final.get("error"),
        )
        await store.complete(job_id, result.model_dump())
    except asyncio.CancelledError:
        # Cancellation is handled by JobStore.cancel(); just propagate.
        raise
    except Exception as exc:
        log.exception("job_run_failed", job_id=job_id, error=str(exc))
        await store.fail(job_id, str(exc))


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/health", response_model=HealthResponse, tags=["meta"])
async def health() -> HealthResponse:
    """Liveness probe — no auth required."""
    return HealthResponse(status="ok", version=__version__, env=settings.app_env)


@app.post(
    "/map",
    response_model=JobSubmitResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["mapping"],
    dependencies=_protected,
)
async def submit_mapping(req: MapRequest) -> JobSubmitResponse:
    """Submit a FHIR mapping job.

    Returns immediately with a ``job_id``. Poll ``GET /jobs/{job_id}`` for
    the result. The agent typically completes in 10-60 s depending on model
    latency and iteration count.
    """
    if not req.source_payload.strip():
        raise HTTPException(status_code=400, detail="source_payload must not be empty")

    store = get_store()
    job = await store.create()

    task = asyncio.create_task(_run_job(job.job_id, req, store))
    await store.start(job.job_id, task)

    log.info(
        "job_submitted",
        job_id=job.job_id,
        target=req.target_profile,
        fmt=req.source_format,
    )
    return JobSubmitResponse(
        job_id=job.job_id,
        status="running",
        poll_url=f"/jobs/{job.job_id}",
    )


@app.get(
    "/jobs/{job_id}",
    response_model=JobResponse,
    tags=["mapping"],
    dependencies=_protected,
)
async def get_job(job_id: str) -> JobResponse:
    """Poll a mapping job by ID.

    Returns the current status. When ``status`` is ``"completed"`` the
    ``result`` field is populated. When ``status`` is ``"failed"`` the
    ``error`` field explains what went wrong.
    """
    store = get_store()
    job = store.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found")
    return _job_to_response(job)


@app.delete(
    "/jobs/{job_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["mapping"],
    dependencies=_protected,
)
async def cancel_job(job_id: str) -> None:
    """Cancel a queued or running job.

    Idempotent — cancelling an already-completed job returns 204 without
    error.
    """
    store = get_store()
    job = store.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found")
    await store.cancel(job_id)


@app.post("/validate", tags=["validation"], dependencies=_protected)
async def validate_resource(req: ValidateRequest) -> dict[str, Any]:
    """Synchronously validate a FHIR resource against a profile via HAPI."""
    from fhir_mapping_agent.tools.validator import validate

    report = await validate(req.resource, req.profile)
    return report.model_dump()
