"""HAPI FHIR validator client.

Wraps the `markiantorno/validator-wrapper`_ REST service (the same image
launched by ``docker-compose.yml``). The wrapper exposes ``POST /validate``
that accepts the official HAPI ``cliContext`` plus inline files and returns
an array of validation outcomes (each carrying a FHIR ``OperationOutcome``).

If the validator is unreachable or returns a non-200, a single ``fatal``
:class:`ValidationIssue` is produced rather than raising — the agent uses
this signal to decide whether to retry or surface the error to the user.

.. _markiantorno/validator-wrapper: https://github.com/inferno-framework/fhir-validator-wrapper
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import structlog

from fhir_mapping_agent.models import ValidationIssue, ValidationReport, ValidationSeverity
from fhir_mapping_agent.settings import settings

log = structlog.get_logger(__name__)

_DEFAULT_TIMEOUT_S = 30.0
# Map FHIR severity codes to our enum.
_SEVERITY_MAP = {
    "fatal": ValidationSeverity.FATAL,
    "error": ValidationSeverity.ERROR,
    "warning": ValidationSeverity.WARNING,
    "information": ValidationSeverity.INFORMATION,
    "informational": ValidationSeverity.INFORMATION,
}


def _build_request_body(resource: dict[str, Any], profile: str, fhir_version: str) -> dict[str, Any]:
    return {
        "cliContext": {
            "sv": fhir_version,
            "profiles": [profile] if profile else [],
            "locale": "en",
        },
        "filesToValidate": [
            {
                "fileName": "resource.json",
                "fileContent": json.dumps(resource),
                "fileType": "json",
            }
        ],
    }


def _location_of(issue: dict[str, Any]) -> str | None:
    for key in ("expression", "location"):
        loc = issue.get(key)
        if isinstance(loc, list) and loc:
            return str(loc[0])
    return None


def _parse_operation_outcome(
    outcome: dict[str, Any], profile: str, resource_type: str
) -> ValidationReport:
    issues: list[ValidationIssue] = []
    for raw in outcome.get("issue", []) or []:
        sev = _SEVERITY_MAP.get(
            (raw.get("severity") or "information").lower(), ValidationSeverity.INFORMATION
        )
        message = (
            (raw.get("details") or {}).get("text")
            or raw.get("diagnostics")
            or raw.get("code")
            or "(no message)"
        )
        issues.append(
            ValidationIssue(
                severity=sev,
                code=str(raw.get("code") or "unknown"),
                location=_location_of(raw),
                message=str(message),
            )
        )
    is_conformant = not any(
        i.severity in (ValidationSeverity.ERROR, ValidationSeverity.FATAL) for i in issues
    )
    return ValidationReport(
        profile=profile,
        resource_type=resource_type,
        is_conformant=is_conformant,
        issues=issues,
    )


def _fatal_report(profile: str, resource_type: str, message: str) -> ValidationReport:
    return ValidationReport(
        profile=profile,
        resource_type=resource_type,
        is_conformant=False,
        issues=[
            ValidationIssue(
                severity=ValidationSeverity.FATAL,
                code="validator-unavailable",
                location=None,
                message=message,
            )
        ],
    )


async def validate(
    resource: dict[str, Any],
    profile: str,
    *,
    fhir_version: str = "4.0.1",
    base_url: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> ValidationReport:
    """Validate a FHIR resource against a profile via the HAPI wrapper.

    Parameters
    ----------
    resource:
        A FHIR resource as a dict (must include ``resourceType``).
    profile:
        Canonical URL of the profile to validate against.
    fhir_version:
        FHIR spec version, default ``4.0.1``.
    base_url:
        Override of the validator base URL (defaults to ``settings.hapi_validator_url``).
    client:
        Optional pre-built ``httpx.AsyncClient`` (used by tests with MockTransport).
    """
    resource_type = str(resource.get("resourceType") or "Unknown")
    url = (base_url or settings.hapi_validator_url).rstrip("/") + "/validate"
    body = _build_request_body(resource, profile, fhir_version)

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=_DEFAULT_TIMEOUT_S)
    try:
        try:
            resp = await http.post(url, json=body)
        except httpx.HTTPError as e:
            log.warning("hapi_validator_unreachable", url=url, error=str(e))
            return _fatal_report(profile, resource_type, f"validator unreachable: {e}")
    finally:
        if owns_client:
            await http.aclose()

    if resp.status_code != 200:
        return _fatal_report(
            profile,
            resource_type,
            f"validator HTTP {resp.status_code}: {resp.text[:200]}",
        )

    try:
        data = resp.json()
    except ValueError as e:
        return _fatal_report(profile, resource_type, f"invalid validator JSON: {e}")

    # validator-wrapper response shape: {"outcomes": [{"outcome": <OperationOutcome>, ...}]}
    outcomes = data.get("outcomes") if isinstance(data, dict) else None
    if isinstance(outcomes, list) and outcomes:
        op = outcomes[0].get("outcome") or {}
    elif isinstance(data, dict) and data.get("resourceType") == "OperationOutcome":
        op = data
    else:
        return _fatal_report(
            profile, resource_type, "unrecognized validator response shape"
        )

    return _parse_operation_outcome(op, profile, resource_type)
