"""Sandboxed Python execution for agent-generated transform code.

Phase 1.1: stub returning input unchanged. Phase 1.2 will:
- Validate generated code via AST allow-list (no imports of os, subprocess, etc.)
- Execute inside a Docker subprocess with CPU/memory/time limits
- Return only the JSON-serializable transformed payload
"""

from typing import Any


class SandboxError(Exception):
    """Raised when sandboxed execution fails or violates constraints."""


async def execute(code: str, payload: Any) -> dict[str, Any]:
    """Execute transform code on payload. Stub returns payload as-is wrapped."""
    if not code:
        raise SandboxError("Empty transform code")
    # Phase 1.2 will actually run code; for now echo for shape testing.
    return {"resourceType": "Patient", "_stub": True, "_echo": str(payload)[:200]}
