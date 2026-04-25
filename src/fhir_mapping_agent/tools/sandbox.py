"""Sandboxed Python execution for agent-generated transform code.

Defense in depth:

1. **AST allow-list** — parse source, walk the tree, and reject any construct
   outside a small whitelist (no imports, no attribute access to dunders,
   no calls to dangerous builtins). Generated code must define a single
   ``transform(payload)`` function.
2. **Subprocess isolation** — execute the validated code in a fresh Python
   subprocess with POSIX rlimits (CPU, address space, file size, fd cap)
   and a wall-clock timeout. The payload is piped via stdin and the
   result returned as JSON on stdout. The subprocess inherits a minimal
   environment (no PATH-derived secrets) and runs with ``-I`` (isolated
   mode) to ignore ``PYTHON*`` env vars and user site-packages.

Future hardening (out of scope for Phase 1.2): run the subprocess inside a
locked-down Docker container, add seccomp/landlock, network namespace.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import json
import os
import resource
import sys
import textwrap
from typing import Any, Final

# --- AST allow-list -----------------------------------------------------------

# Names allowed to appear as Name/Attribute references in generated code.
_ALLOWED_BUILTINS: Final[frozenset[str]] = frozenset(
    {
        # type constructors / coercions
        "bool",
        "int",
        "float",
        "str",
        "bytes",
        "list",
        "tuple",
        "dict",
        "set",
        "frozenset",
        "len",
        "range",
        "enumerate",
        "zip",
        "map",
        "filter",
        "sorted",
        "reversed",
        "sum",
        "min",
        "max",
        "abs",
        "round",
        "any",
        "all",
        "isinstance",
        "print",
    }
)

# Builtins/names explicitly forbidden even if they slip past whitelist logic.
_DENIED_NAMES: Final[frozenset[str]] = frozenset(
    {
        "__import__",
        "eval",
        "exec",
        "compile",
        "open",
        "input",
        "globals",
        "locals",
        "vars",
        "getattr",
        "setattr",
        "delattr",
        "hasattr",
        "breakpoint",
        "help",
        "exit",
        "quit",
        "memoryview",
        "object",
        "type",
        "super",
        "classmethod",
        "staticmethod",
    }
)

# Disallowed AST nodes (whole categories).
_FORBIDDEN_NODES: Final[tuple[type[ast.AST], ...]] = (
    ast.Import,
    ast.ImportFrom,
    ast.Global,
    ast.Nonlocal,
    ast.With,
    ast.AsyncWith,
    ast.AsyncFor,
    ast.AsyncFunctionDef,
    ast.Await,
    ast.Yield,
    ast.YieldFrom,
    ast.Lambda,
    ast.ClassDef,
    ast.Try,
    ast.TryStar,
    ast.Raise,
    ast.Delete,
)


class SandboxError(Exception):
    """Raised when sandboxed execution fails or violates constraints."""


def _check_attribute_chain(node: ast.Attribute) -> None:
    """Reject attribute access touching dunders (``__class__``, ``__globals__``, ...)."""
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        if cur.attr.startswith("__") and cur.attr.endswith("__"):
            raise SandboxError(f"dunder attribute access is forbidden: .{cur.attr}")
        cur = cur.value


def _validate_ast(code: str) -> ast.Module:
    """Parse and walk the AST, raising :class:`SandboxError` on any violation."""
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as e:
        raise SandboxError(f"syntax error in generated code: {e}") from e

    fn_names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    non_fn = [n for n in tree.body if not isinstance(n, ast.FunctionDef)]
    if non_fn:
        raise SandboxError(
            f"only top-level `def` statements are allowed; found {type(non_fn[0]).__name__}"
        )
    if "transform" not in fn_names:
        raise SandboxError("generated code must define `def transform(payload): ...`")

    for node in ast.walk(tree):
        if isinstance(node, _FORBIDDEN_NODES):
            raise SandboxError(f"forbidden construct: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id in _DENIED_NAMES:
            raise SandboxError(f"forbidden name reference: {node.id}")
        if isinstance(node, ast.Attribute):
            _check_attribute_chain(node)
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _DENIED_NAMES
        ):
            raise SandboxError(f"forbidden call: {node.func.id}(...)")

    return tree


def validate_code(code: str) -> None:
    """Public hook: raises :class:`SandboxError` if `code` is not safe to run."""
    if not code or not code.strip():
        raise SandboxError("Empty transform code")
    _validate_ast(code)


# --- Subprocess runner --------------------------------------------------------

# Runner script executed in the child interpreter. It rebuilds the allow-listed
# builtins, exec's the generated code, calls ``transform(payload)``, and writes
# ``__SANDBOX_RESULT__<json>`` to stdout. Anything else printed by user code is
# captured but ignored for the return value.
_RUNNER_TEMPLATE: Final[str] = textwrap.dedent(
    """
    import builtins, json, sys
    _allowed = {allowed!r}
    _safe_builtins = {{n: getattr(builtins, n) for n in _allowed if hasattr(builtins, n)}}
    _payload = json.loads(sys.stdin.read())
    _user_code = {code!r}
    _ns = {{"__builtins__": _safe_builtins}}
    exec(compile(_user_code, "<sandbox>", "exec"), _ns)
    _fn = _ns.get("transform")
    if _fn is None:
        print("__SANDBOX_ERROR__missing transform()", file=sys.stderr)
        sys.exit(2)
    _result = _fn(_payload)
    sys.stdout.write("__SANDBOX_RESULT__" + json.dumps(_result, default=str))
    """
).strip()


# Resource limits applied in the child process.
_CPU_SECONDS: Final[int] = 5
_ADDRESS_SPACE_BYTES: Final[int] = 256 * 1024 * 1024  # 256 MiB
_FILE_SIZE_BYTES: Final[int] = 1024 * 1024  # 1 MiB max stdout
_WALLCLOCK_SECONDS: Final[float] = 8.0
_RESULT_MARKER: Final[str] = "__SANDBOX_RESULT__"


def _apply_rlimits() -> None:  # pragma: no cover - runs only in child
    resource.setrlimit(resource.RLIMIT_CPU, (_CPU_SECONDS, _CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_AS, (_ADDRESS_SPACE_BYTES, _ADDRESS_SPACE_BYTES))
    resource.setrlimit(resource.RLIMIT_FSIZE, (_FILE_SIZE_BYTES, _FILE_SIZE_BYTES))
    with contextlib.suppress(ValueError, OSError):
        resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))


async def execute(code: str, payload: Any) -> dict[str, Any]:
    """Validate, then execute `code` against `payload` in an isolated subprocess.

    Returns the parsed JSON result of ``transform(payload)``. Raises
    :class:`SandboxError` on any validation failure, runtime error,
    timeout, or non-dict result.
    """
    validate_code(code)

    runner_src = _RUNNER_TEMPLATE.format(allowed=sorted(_ALLOWED_BUILTINS), code=code)

    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }

    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-c",
            runner_src,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd="/tmp",
            preexec_fn=_apply_rlimits if os.name == "posix" else None,
        )
    except OSError as e:
        raise SandboxError(f"failed to spawn sandbox subprocess: {e}") from e

    try:
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(input=json.dumps(payload, default=str).encode("utf-8")),
            timeout=_WALLCLOCK_SECONDS,
        )
    except TimeoutError as e:
        proc.kill()
        await proc.wait()
        raise SandboxError(f"sandbox execution exceeded {_WALLCLOCK_SECONDS}s wall clock") from e

    if proc.returncode != 0:
        raise SandboxError(
            f"sandbox subprocess exited {proc.returncode}: "
            f"{stderr_b.decode('utf-8', errors='replace').strip()[:500]}"
        )

    stdout = stdout_b.decode("utf-8", errors="replace")
    marker = stdout.rfind(_RESULT_MARKER)
    if marker < 0:
        raise SandboxError("sandbox produced no result marker")
    raw_json = stdout[marker + len(_RESULT_MARKER) :].strip()
    try:
        result = json.loads(raw_json)
    except json.JSONDecodeError as e:
        raise SandboxError(f"sandbox result was not valid JSON: {e}") from e

    if not isinstance(result, dict):
        raise SandboxError(
            f"transform() must return a dict (FHIR resource); got {type(result).__name__}"
        )
    return result
