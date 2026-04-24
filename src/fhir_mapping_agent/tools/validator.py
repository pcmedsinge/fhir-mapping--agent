"""HAPI FHIR validator client.

Phase 1.1: stub. Phase 1.2 will POST to HAPI validator-wrapper REST API.
"""

from typing import Any

from fhir_mapping_agent.models import ValidationReport


async def validate(resource: dict[str, Any], profile: str) -> ValidationReport:
    """Validate a FHIR resource against a profile. Stub implementation."""
    resource_type = resource.get("resourceType", "Unknown")
    return ValidationReport(
        profile=profile,
        resource_type=resource_type,
        is_conformant=True,
        issues=[],
    )
