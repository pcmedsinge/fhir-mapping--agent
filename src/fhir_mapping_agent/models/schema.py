"""Source-side data models: what is being mapped FROM."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class SourceFormat(StrEnum):
    HL7V2 = "hl7v2"
    CSV = "csv"
    JSON = "json"
    XML = "xml"


class SourceSchema(BaseModel):
    """A description of the source data structure (inferred or declared)."""

    format: SourceFormat
    name: str = Field(description="Human-readable name e.g. 'ADT^A01' or 'patient_csv_v3'")
    fields: dict[str, str] = Field(
        default_factory=dict,
        description="Field path -> inferred type/description",
    )
    sample_size: int = Field(default=0, ge=0)
    raw_excerpt: str | None = Field(
        default=None,
        description="A small representative excerpt of the source data (truncated, sanitized)",
    )


class SourceSample(BaseModel):
    """An individual source record to be transformed."""

    format: SourceFormat
    payload: Any = Field(description="Raw or parsed source payload")
    record_id: str | None = None
