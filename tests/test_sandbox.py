"""Tests for the AST allow-list and subprocess sandbox."""

import pytest

from fhir_mapping_agent.tools import sandbox

# --- AST validation -----------------------------------------------------------


def test_validate_rejects_empty() -> None:
    with pytest.raises(sandbox.SandboxError):
        sandbox.validate_code("")


def test_validate_rejects_import() -> None:
    with pytest.raises(sandbox.SandboxError, match="Import"):
        sandbox.validate_code("import os\ndef transform(p):\n    return {}\n")


def test_validate_rejects_from_import() -> None:
    with pytest.raises(sandbox.SandboxError, match="ImportFrom"):
        sandbox.validate_code("from os import system\ndef transform(p):\n    return {}\n")


def test_validate_rejects_eval_call() -> None:
    code = "def transform(p):\n    return eval('1+1')\n"
    with pytest.raises(sandbox.SandboxError, match="forbidden"):
        sandbox.validate_code(code)


def test_validate_rejects_dunder_attr() -> None:
    code = "def transform(p):\n    return p.__class__.__mro__\n"
    with pytest.raises(sandbox.SandboxError, match="dunder"):
        sandbox.validate_code(code)


def test_validate_rejects_open() -> None:
    code = "def transform(p):\n    return open('/etc/passwd').read()\n"
    with pytest.raises(sandbox.SandboxError):
        sandbox.validate_code(code)


def test_validate_rejects_lambda() -> None:
    code = "transform = lambda p: {}\n"
    with pytest.raises(sandbox.SandboxError):
        sandbox.validate_code(code)


def test_validate_rejects_top_level_assignment() -> None:
    code = "X = 1\ndef transform(p):\n    return {}\n"
    with pytest.raises(sandbox.SandboxError, match="only top-level"):
        sandbox.validate_code(code)


def test_validate_requires_transform_function() -> None:
    code = "def helper(p):\n    return {}\n"
    with pytest.raises(sandbox.SandboxError, match="transform"):
        sandbox.validate_code(code)


def test_validate_accepts_safe_code() -> None:
    code = (
        "def helper(x):\n"
        "    return str(x).upper()\n"
        "def transform(payload):\n"
        "    return {'resourceType': 'Patient', 'id': helper(payload.get('id', '0'))}\n"
    )
    sandbox.validate_code(code)  # must not raise


# --- Subprocess execution ----------------------------------------------------


@pytest.mark.asyncio
async def test_execute_passthrough() -> None:
    code = (
        "def transform(payload):\n"
        "    return {'resourceType': 'Patient', 'name': [{'given': [payload['first']]}]}\n"
    )
    result = await sandbox.execute(code, {"first": "Jane"})
    assert result["resourceType"] == "Patient"
    assert result["name"][0]["given"] == ["Jane"]


@pytest.mark.asyncio
async def test_execute_rejects_import_at_runtime() -> None:
    # AST validator should catch this before the subprocess ever spawns.
    with pytest.raises(sandbox.SandboxError):
        await sandbox.execute("import os\ndef transform(p):\n    return {}\n", {})


@pytest.mark.asyncio
async def test_execute_rejects_non_dict_result() -> None:
    code = "def transform(payload):\n    return [1, 2, 3]\n"
    with pytest.raises(sandbox.SandboxError, match="must return a dict"):
        await sandbox.execute(code, {})


@pytest.mark.asyncio
async def test_execute_handles_runtime_error() -> None:
    code = "def transform(payload):\n    return {'x': 1 / 0}\n"
    with pytest.raises(sandbox.SandboxError):
        await sandbox.execute(code, {})
