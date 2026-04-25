"""FastAPI entrypoint for the FHIR Mapping Agent."""

from contextlib import asynccontextmanager
from typing import Any

import structlog
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from fhir_mapping_agent import __version__
from fhir_mapping_agent.models import SourceFormat
from fhir_mapping_agent.settings import settings

log = structlog.get_logger()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log.info("startup", env=settings.app_env, version=__version__)
    yield
    log.info("shutdown")


app = FastAPI(
    title="FHIR Mapping Agent",
    description="Autonomous LLM agent that maps healthcare data into conformant FHIR resources.",
    version=__version__,
    lifespan=lifespan,
)


class HealthResponse(BaseModel):
    status: str
    version: str
    env: str


@app.get("/health", response_model=HealthResponse, tags=["meta"])
async def health() -> HealthResponse:
    return HealthResponse(status="ok", version=__version__, env=settings.app_env)


class MapRequest(BaseModel):
    source_format: SourceFormat
    source_payload: str = Field(description="Raw source data (HL7v2 message, CSV row, JSON, etc.)")
    target_profile: str = Field(
        description="Canonical URL of target FHIR profile",
        examples=["http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient"],
    )
    max_iterations: int = Field(default=5, ge=1, le=20)


class MapResult(BaseModel):
    status: str
    iterations: int
    is_conformant: bool
    target_resource_type: str
    transformed_resource: dict[str, Any] | None = None
    validation: dict[str, Any] | None = None
    history: list[str] = Field(default_factory=list)
    error: str | None = None


@app.post("/map", response_model=MapResult, tags=["mapping"])
async def submit_mapping(req: MapRequest) -> MapResult:
    """Run the LangGraph mapping agent end-to-end and return the final state."""
    if not req.source_payload.strip():
        raise HTTPException(status_code=400, detail="source_payload is empty")
    log.info("map_submitted", target=req.target_profile, fmt=req.source_format)

    from fhir_mapping_agent.agent import run_mapping

    # Derive the target resourceType from the canonical profile URL's last segment
    # in the absence of an explicit field on the request. Best-effort heuristic.
    target_type = req.target_profile.rsplit("/", 1)[-1].split("-")[-1].title() or "Patient"

    final = await run_mapping(
        source_format=req.source_format,
        source_payload=req.source_payload,
        target_profile=req.target_profile,
        target_resource_type=target_type,
        max_iterations=req.max_iterations,
    )
    report = final.get("last_validation")
    return MapResult(
        status="ok" if (report and report.is_conformant) else "non_conformant",
        iterations=int(final.get("iteration", 0)),
        is_conformant=bool(report and report.is_conformant),
        target_resource_type=target_type,
        transformed_resource=final.get("transformed_resource"),
        validation=report.model_dump() if report else None,
        history=list(final.get("history", [])),
        error=final.get("error"),
    )


class ValidateRequest(BaseModel):
    resource: dict[str, Any]
    profile: str


@app.post("/validate", tags=["validation"])
async def validate_resource(req: ValidateRequest) -> dict[str, Any]:
    """Validate a FHIR resource against a profile. Phase 1.2 wires the HAPI client."""
    from fhir_mapping_agent.tools.validator import validate

    report = await validate(req.resource, req.profile)
    return report.model_dump()
