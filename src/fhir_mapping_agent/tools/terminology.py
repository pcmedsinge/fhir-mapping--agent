"""Terminology lookup (LOINC, SNOMED, RxNorm, ICD-10) via tx.fhir.org.

Phase 1.1: stub. Phase 1.2 will use httpx against the configured terminology server.
"""

from pydantic import BaseModel


class CodeLookupResult(BaseModel):
    system: str
    code: str
    display: str | None = None
    found: bool = False


async def lookup(system: str, code: str) -> CodeLookupResult:
    """Look up a code in a terminology system. Stub implementation."""
    return CodeLookupResult(system=system, code=code, display=None, found=False)
