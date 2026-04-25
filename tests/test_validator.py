"""Tests for the HAPI validator client (mocked transport)."""

import json

import httpx
import pytest

from fhir_mapping_agent.models import ValidationSeverity
from fhir_mapping_agent.tools import validator


def _mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_validate_parses_conformant_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["cliContext"]["sv"] == "4.0.1"
        assert body["cliContext"]["profiles"] == ["http://example.org/p"]
        return httpx.Response(
            200,
            json={
                "outcomes": [
                    {
                        "outcome": {
                            "resourceType": "OperationOutcome",
                            "issue": [
                                {
                                    "severity": "information",
                                    "code": "informational",
                                    "diagnostics": "all good",
                                }
                            ],
                        }
                    }
                ]
            },
        )

    async with _mock_client(handler) as http:
        report = await validator.validate(
            {"resourceType": "Patient"},
            "http://example.org/p",
            base_url="http://hapi.test",
            client=http,
        )

    assert report.is_conformant is True
    assert report.error_count == 0
    assert len(report.issues) == 1
    assert report.issues[0].severity == ValidationSeverity.INFORMATION


@pytest.mark.asyncio
async def test_validate_parses_errors() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "outcomes": [
                    {
                        "outcome": {
                            "resourceType": "OperationOutcome",
                            "issue": [
                                {
                                    "severity": "error",
                                    "code": "required",
                                    "details": {"text": "missing Patient.identifier"},
                                    "expression": ["Patient.identifier"],
                                },
                                {
                                    "severity": "warning",
                                    "code": "best-practice",
                                    "diagnostics": "consider adding gender",
                                },
                            ],
                        }
                    }
                ]
            },
        )

    async with _mock_client(handler) as http:
        report = await validator.validate(
            {"resourceType": "Patient"},
            "http://example.org/p",
            base_url="http://hapi.test",
            client=http,
        )

    assert report.is_conformant is False
    assert report.error_count == 1
    assert report.warning_count == 1
    assert report.issues[0].location == "Patient.identifier"


@pytest.mark.asyncio
async def test_validate_handles_http_failure() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="upstream down")

    async with _mock_client(handler) as http:
        report = await validator.validate(
            {"resourceType": "Patient"},
            "http://example.org/p",
            base_url="http://hapi.test",
            client=http,
        )

    assert report.is_conformant is False
    assert report.issues[0].severity == ValidationSeverity.FATAL
    assert "503" in report.issues[0].message


@pytest.mark.asyncio
async def test_validate_handles_unreachable_host() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    async with _mock_client(handler) as http:
        report = await validator.validate(
            {"resourceType": "Patient"},
            "http://example.org/p",
            base_url="http://hapi.test",
            client=http,
        )

    assert report.is_conformant is False
    assert report.issues[0].code == "validator-unavailable"
