"""Sanity tests for Pydantic models."""

from fhir_mapping_agent.models import (
    FieldMapping,
    MappingSpec,
    SourceFormat,
    SourceSchema,
    ValidationIssue,
    ValidationReport,
    ValidationSeverity,
)


def test_source_schema_minimal() -> None:
    s = SourceSchema(format=SourceFormat.HL7V2, name="ADT^A01")
    assert s.format == SourceFormat.HL7V2
    assert s.fields == {}


def test_mapping_spec_round_trip() -> None:
    spec = MappingSpec(
        source_schema_name="patient_csv_v1",
        target_profile="http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
        target_resource_type="Patient",
        mappings=[
            FieldMapping(source_path="first_name", fhir_path="Patient.name.given"),
        ],
    )
    assert spec.iteration == 0
    assert spec.mappings[0].confidence == 1.0
    # Round-trip
    assert MappingSpec.model_validate(spec.model_dump()) == spec


def test_validation_report_counts_severity() -> None:
    report = ValidationReport(
        profile="http://example.org/Patient",
        resource_type="Patient",
        is_conformant=False,
        issues=[
            ValidationIssue(severity=ValidationSeverity.ERROR, code="required", message="missing"),
            ValidationIssue(
                severity=ValidationSeverity.WARNING, code="best-practice", message="hint"
            ),
            ValidationIssue(severity=ValidationSeverity.FATAL, code="structure", message="bad"),
        ],
    )
    assert report.error_count == 2
    assert report.warning_count == 1
