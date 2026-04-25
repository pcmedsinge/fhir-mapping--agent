"""Mapping spec: the agent's proposed transformation."""

from pydantic import BaseModel, Field


class FieldMapping(BaseModel):
    """A single source-field -> FHIR-path mapping."""

    source_path: str = Field(description="e.g. 'PID-5.1' or 'patient.first_name'")
    fhir_path: str = Field(description="FHIRPath expression e.g. 'Patient.name.given'")
    transform: str | None = Field(
        default=None,
        description="Optional Python expression applied to the source value",
    )
    notes: str | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class MappingSpec(BaseModel):
    """Complete mapping from a source schema to a FHIR profile."""

    source_schema_name: str
    target_profile: str = Field(
        description="Canonical URL of the target FHIR profile, e.g. http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient"
    )
    target_resource_type: str = Field(description="e.g. 'Patient', 'Observation'")
    fhir_version: str = Field(default="4.0.1")
    mappings: list[FieldMapping] = Field(default_factory=list)
    generated_code: str | None = Field(
        default=None,
        description="Python source code implementing the transform (validated by AST allow-list before execution)",
    )
    iteration: int = Field(default=0, ge=0, description="Refinement iteration number")

    # TODO(phase-1.4): explicit handling of source fields with no profile mapping.
    # Add `unmapped_fields: list[str]` and a structured `extensions: list[ExtensionMapping]`
    # so custom fields can be preserved as FHIR extensions (3 strategies: drop+warn,
    # map to known IG extension, generate custom extension under client namespace).
    # See docs/usecases.md sec 2.8.
