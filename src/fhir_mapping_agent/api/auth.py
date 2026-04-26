"""API key authentication dependency for FastAPI.

When ``settings.api_key`` is None (default), auth is disabled — every request
is allowed through. Set ``API_KEY=<secret>`` in the environment to enable.

Usage in route handlers::

    @app.post("/map")
    async def submit(req: MapRequest, _: None = Depends(require_api_key)):
        ...
"""

from __future__ import annotations

import secrets

import structlog
from fastapi import HTTPException, Security, status
from fastapi.security import APIKeyHeader

from fhir_mapping_agent.settings import settings

log = structlog.get_logger(__name__)

_API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)


async def require_api_key(api_key: str | None = Security(_API_KEY_HEADER)) -> None:
    """FastAPI dependency — raises 401 if the key is wrong when auth is enabled."""
    if settings.api_key is None:
        # Auth disabled — pass through.
        return
    if api_key is None or not secrets.compare_digest(api_key, settings.api_key):
        log.warning("auth_failed", provided=bool(api_key))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header",
        )
