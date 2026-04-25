"""Smoke tests for tool stubs (real implementations land in Phase 1.2+).

Sandbox + validator have dedicated suites in `test_sandbox.py` /
`test_validator.py`; this file covers the remaining stubs.
"""

import pytest

from fhir_mapping_agent.models import SourceFormat
from fhir_mapping_agent.tools import sandbox, schema, terminology


def test_schema_introspect_stub() -> None:
    s = schema.introspect(SourceFormat.JSON, '{"a": 1}', name="x")
    assert s.format == SourceFormat.JSON
    assert s.raw_excerpt is not None


@pytest.mark.asyncio
async def test_sandbox_rejects_empty_code() -> None:
    with pytest.raises(sandbox.SandboxError):
        await sandbox.execute("", {"a": 1})


@pytest.mark.asyncio
async def test_terminology_lookup_stub() -> None:
    result = await terminology.lookup("http://loinc.org", "1234-5")
    assert result.system == "http://loinc.org"
    assert result.code == "1234-5"
    assert result.found is False
