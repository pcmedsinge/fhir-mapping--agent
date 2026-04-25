"""Observability package: thin wrappers around third-party tracing/metric tools.

Currently exposes Langfuse spans + generations via context managers. All
helpers gracefully no-op if the relevant credentials aren't configured —
tests, CI, and local dev runs work without setup.
"""

from fhir_mapping_agent.observability.langfuse import (
    flush,
    generation,
    get_client,
    span,
    trace,
)

__all__ = ["flush", "generation", "get_client", "span", "trace"]
