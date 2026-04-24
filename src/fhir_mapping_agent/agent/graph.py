"""LangGraph state machine for the mapping agent.

Phase 1.1: skeleton only. Phase 1.2 implements the full graph:
    analyze -> propose_mapping -> generate_code -> run_sandbox
        -> validate -> reflect -> (loop or finalize)
"""

from typing import TypedDict

from fhir_mapping_agent.models import MappingSpec, SourceSchema, ValidationReport


class AgentState(TypedDict, total=False):
    """Shared state passed between LangGraph nodes."""

    source_schema: SourceSchema
    target_profile: str
    mapping: MappingSpec
    last_validation: ValidationReport
    iteration: int
    max_iterations: int
    history: list[str]


def build_graph() -> None:
    """Build the LangGraph StateGraph. Stub for Phase 1.1."""
    # Phase 1.2: wire nodes (analyze, propose_mapping, generate_code,
    # run_sandbox, validate, reflect) and conditional edges.
    return None
