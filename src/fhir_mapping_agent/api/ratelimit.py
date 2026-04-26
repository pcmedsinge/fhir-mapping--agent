"""Simple in-process sliding-window rate limiter.

One limiter instance lives for the lifetime of the FastAPI process. When
``settings.rate_limit_rpm`` is 0, the limiter is disabled (all requests pass).

The "key" for rate-limiting is the resolved API key when auth is enabled, or
the client IP address when auth is disabled. The IP is read from the
``X-Forwarded-For`` header (set by Azure Front Door / Container Apps ingress)
and falls back to the direct connection address.

Design note:
  This is a single-process, in-memory implementation. It resets on pod restart.
  For multi-replica deployments, move the counter to Redis. Acceptable trade-off
  for a scale-to-zero Container Apps demo deployment.
"""

from __future__ import annotations

import time
from collections import defaultdict

import structlog
from fastapi import HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader

from fhir_mapping_agent.settings import settings

log = structlog.get_logger(__name__)

_API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)


class _SlidingWindowLimiter:
    def __init__(self, max_calls: int, window_seconds: int) -> None:
        self._max = max_calls
        self._window = window_seconds
        self._calls: dict[str, list[float]] = defaultdict(list)

    def is_allowed(self, key: str) -> bool:
        if self._max == 0:
            return True
        now = time.monotonic()
        window_start = now - self._window
        bucket = self._calls[key]
        # Evict timestamps outside the window
        self._calls[key] = [t for t in bucket if t > window_start]
        if len(self._calls[key]) >= self._max:
            return False
        self._calls[key].append(now)
        return True


# Module-level singleton initialised lazily.
_limiter: _SlidingWindowLimiter | None = None


def _get_limiter() -> _SlidingWindowLimiter:
    global _limiter
    if _limiter is None:
        _limiter = _SlidingWindowLimiter(
            max_calls=settings.rate_limit_rpm,
            window_seconds=60,
        )
    return _limiter


def _reset_for_tests() -> None:
    global _limiter
    _limiter = None


def _client_key(request: Request, api_key: str | None) -> str:
    """Derive the rate-limit bucket key for this request."""
    if api_key and settings.api_key:
        # Auth enabled — key per API key so shared IPs (e.g. corporate NAT) don't collide
        return f"key:{api_key}"
    # Auth disabled — fall back to IP
    forwarded = request.headers.get("X-Forwarded-For")
    ip = (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )
    return f"ip:{ip}"


async def check_rate_limit(
    request: Request,
    api_key: str | None = Security(_API_KEY_HEADER),
) -> None:
    """FastAPI dependency — raises 429 if the caller has exceeded their rate limit."""
    key = _client_key(request, api_key)
    if not _get_limiter().is_allowed(key):
        log.warning("rate_limit_exceeded", key=key)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded: max {settings.rate_limit_rpm} requests/minute",
            headers={"Retry-After": "60"},
        )
