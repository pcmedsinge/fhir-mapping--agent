"""Langfuse v3/v4 wrapper.

Why a wrapper at all? Three reasons:

1. **Graceful degrade** — if ``LANGFUSE_PUBLIC_KEY`` / ``LANGFUSE_SECRET_KEY``
   aren't set, every helper here is a no-op. Tests and CI run without
   credentials.
2. **Decoupling** — the Langfuse SDK changes API across major versions
   (v2 used context managers on a Trace object, v3+ uses OpenTelemetry-style
   ``start_as_current_observation``). One wrapper means swap-in-place later.
3. **Async-friendly** — exposes plain context managers that work in both
   sync and async contexts (Langfuse uses OTel under the hood, which handles
   async propagation).

Usage::

    from fhir_mapping_agent.observability import span, generation, trace

    async def my_node(state):
        with span("analyze", iteration=state["iteration"]):
            result = do_work()
        return result

    async def my_llm_call(prompt):
        with generation("propose", model="gpt-4o-mini", input=prompt) as gen:
            response = await client.chat.completions.create(...)
            if gen:
                gen.update(output=response.choices[0].message.content,
                           usage_details={"input": response.usage.prompt_tokens,
                                          "output": response.usage.completion_tokens})
            return response
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import structlog

from fhir_mapping_agent.settings import settings

log = structlog.get_logger(__name__)

_client: Any | None = None
_initialized: bool = False


def get_client() -> Any | None:
    """Return a singleton Langfuse client, or ``None`` if credentials aren't set.

    Memoized after first call. Safe to call repeatedly. Failure to import or
    initialize the SDK is logged once and treated as "no observability".
    """
    global _client, _initialized
    if _initialized:
        return _client
    _initialized = True

    if not settings.langfuse_public_key or not settings.langfuse_secret_key:
        log.debug("langfuse_disabled", reason="credentials not set")
        return None

    try:
        from langfuse import Langfuse
    except ImportError as exc:
        log.warning("langfuse_import_failed", error=str(exc))
        return None

    try:
        _client = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )
    except Exception as exc:
        log.warning("langfuse_init_failed", error=str(exc))
        return None

    log.info("langfuse_enabled", host=settings.langfuse_host)
    return _client


@contextmanager
def trace(name: str, **metadata: Any) -> Iterator[Any]:
    """Context manager wrapping a whole agent run as the root span.

    Yields the underlying Langfuse object (or ``None`` when disabled) so
    callers can attach output / metadata via ``.update(...)``.
    """
    client = get_client()
    if client is None:
        yield None
        return
    md = metadata or None
    with client.start_as_current_observation(name=name, as_type="span", metadata=md) as obs:
        yield obs


@contextmanager
def span(name: str, **metadata: Any) -> Iterator[Any]:
    """Context manager wrapping one inner step (one node, one tool call)."""
    client = get_client()
    if client is None:
        yield None
        return
    md = metadata or None
    with client.start_as_current_observation(name=name, as_type="span", metadata=md) as obs:
        yield obs


@contextmanager
def generation(
    name: str,
    *,
    model: str,
    input: Any = None,
    **metadata: Any,
) -> Iterator[Any]:
    """Context manager wrapping one LLM call.

    The caller is responsible for setting ``output`` and ``usage_details``
    via ``obs.update(...)`` once the LLM response is in hand. Doing it
    inside the context (vs after) means token usage is attached to the span
    before it closes.
    """
    client = get_client()
    if client is None:
        yield None
        return
    md = metadata or None
    with client.start_as_current_observation(
        name=name, as_type="generation", model=model, input=input, metadata=md
    ) as obs:
        yield obs


def flush() -> None:
    """Force-send any buffered traces. Call before process exit."""
    client = get_client()
    if client is None:
        return
    try:
        client.flush()
    except Exception as exc:
        log.warning("langfuse_flush_failed", error=str(exc))


def _reset_for_tests() -> None:
    """Reset the singleton state. Pytest fixtures use this."""
    global _client, _initialized
    _client = None
    _initialized = False
