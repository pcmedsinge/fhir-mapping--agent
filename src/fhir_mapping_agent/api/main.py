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


class MapResponse(BaseModel):
    job_id: str
    status: str
    message: str


@app.post("/map", response_model=MapResponse, tags=["mapping"], status_code=202)
async def submit_mapping(req: MapRequest) -> MapResponse:
    """Submit a mapping job. Phase 1.2 will dispatch to the LangGraph agent."""
    if not req.source_payload.strip():
        raise HTTPException(status_code=400, detail="source_payload is empty")
    log.info("map_submitted", target=req.target_profile, fmt=req.source_format)
    return MapResponse(
        job_id="stub-0001",
        status="accepted",
        message="Phase 1.1 stub — agent execution lands in Phase 1.2.",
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
