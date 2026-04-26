"""In-memory async job store for long-running mapping runs.

Design constraints (intentional for Phase 1.4):
- Single-process, in-memory only — jobs are lost on pod restart.
- Acceptable for a scale-to-zero portfolio/demo deployment.
- Replace with a Postgres-backed store (e.g. SQLAlchemy + asyncpg) if you need
  durability or horizontal scaling in a future phase.
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

import structlog
from pydantic import BaseModel, Field

log = structlog.get_logger(__name__)

JobStatus = Literal["queued", "running", "completed", "failed", "cancelled"]


class JobRecord(BaseModel):
    """Snapshot of one async mapping job."""

    job_id: str
    status: JobStatus = "queued"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    completed_at: datetime | None = None
    # Serialised MapResult (dict) or None while in flight
    result: dict[str, Any] | None = None
    error: str | None = None


class JobStore:
    """Thread-safe (asyncio-safe) in-memory job store with TTL eviction."""

    def __init__(self, max_jobs: int = 1000, ttl_seconds: int = 3600) -> None:
        self._jobs: dict[str, JobRecord] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._max = max_jobs
        self._ttl = ttl_seconds
        self._lock = asyncio.Lock()

    # ---- public API ----------------------------------------------------------

    async def create(self) -> JobRecord:
        """Allocate a new job record. Evicts expired jobs if at capacity."""
        async with self._lock:
            self._evict()
            if len(self._jobs) >= self._max:
                raise RuntimeError("Job store is full; try again later")
            job = JobRecord(job_id=str(uuid4()))
            self._jobs[job.job_id] = job
            log.debug("job_created", job_id=job.job_id)
            return job

    def get(self, job_id: str) -> JobRecord | None:
        return self._jobs.get(job_id)

    async def start(self, job_id: str, task: asyncio.Task[None]) -> None:
        async with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.status = "running"
            job.started_at = datetime.now(UTC)
            self._tasks[job_id] = task

    async def complete(self, job_id: str, result: dict[str, Any]) -> None:
        async with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.status = "completed"
            job.completed_at = datetime.now(UTC)
            job.result = result
            self._tasks.pop(job_id, None)
            log.info("job_completed", job_id=job_id)

    async def fail(self, job_id: str, error: str) -> None:
        async with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.status = "failed"
            job.completed_at = datetime.now(UTC)
            job.error = error
            self._tasks.pop(job_id, None)
            log.warning("job_failed", job_id=job_id, error=error)

    async def cancel(self, job_id: str) -> bool:
        """Cancel a queued or running job. Returns True if cancellation was applied."""
        async with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status in ("completed", "failed", "cancelled"):
                return False
            task = self._tasks.pop(job_id, None)
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    pass
            job.status = "cancelled"
            job.completed_at = datetime.now(UTC)
            log.info("job_cancelled", job_id=job_id)
            return True

    def cleanup_expired(self) -> int:
        """Remove jobs older than TTL. Returns count removed."""
        cutoff = datetime.now(UTC).timestamp() - self._ttl
        to_delete = [
            jid
            for jid, job in self._jobs.items()
            if job.created_at.timestamp() < cutoff
            and job.status in ("completed", "failed", "cancelled")
        ]
        for jid in to_delete:
            del self._jobs[jid]
        if to_delete:
            log.debug("jobs_evicted", count=len(to_delete))
        return len(to_delete)

    # ---- internals -----------------------------------------------------------

    def _evict(self) -> None:
        """Best-effort eviction; called inside lock."""
        if len(self._jobs) < self._max:
            return
        self.cleanup_expired()


# Module-level singleton — shared across the FastAPI app lifecycle.
_store: JobStore | None = None


def get_store() -> JobStore:
    """Return the module-level singleton. Initialised by the FastAPI lifespan."""
    if _store is None:
        raise RuntimeError("JobStore not initialised — call init_store() in lifespan")
    return _store


def init_store(max_jobs: int = 1000, ttl_seconds: int = 3600) -> JobStore:
    global _store
    _store = JobStore(max_jobs=max_jobs, ttl_seconds=ttl_seconds)
    return _store


def _reset_for_tests() -> None:
    """Reset singleton for test isolation."""
    global _store
    _store = None
