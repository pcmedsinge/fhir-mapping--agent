"""Schema introspection tool — infers SourceSchema from raw payloads.

Phase 1.1: stub returning a minimal schema. Real inference lands in Phase 1.2.
"""

from fhir_mapping_agent.models import SourceFormat, SourceSchema


def introspect(format: SourceFormat, raw: str, name: str = "unknown") -> SourceSchema:
    """Infer a SourceSchema from a sample payload. Stub implementation."""
    return SourceSchema(
        format=format,
        name=name,
        fields={},
        sample_size=1,
        raw_excerpt=raw[:500] if raw else None,
    )
