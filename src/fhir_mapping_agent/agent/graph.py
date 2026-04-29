"""LangGraph state machine for the mapping agent.

Pipeline (Phase 1.2)::

    analyze -> propose_mapping -> generate_code -> run_sandbox
        -> validate -> reflect -> (loop back to propose_mapping | END)

Each LLM-driven step is delegated to an injectable :class:`LLMClient`
protocol so tests can run the whole graph deterministically without an
OpenAI key. The real :class:`OpenAILLMClient` is lazy-imported and used
when no client is supplied to :func:`build_graph`.
"""

from __future__ import annotations

from typing import Any, Protocol, TypedDict

import structlog
from langgraph.graph import END, START, StateGraph

from fhir_mapping_agent.models import (
    FieldMapping,
    MappingSpec,
    SourceFormat,
    SourceSchema,
    ValidationIssue,
    ValidationReport,
    ValidationSeverity,
)
from fhir_mapping_agent.observability import flush as _obs_flush
from fhir_mapping_agent.observability import span, trace
from fhir_mapping_agent.tools import sandbox, schema, validator

log = structlog.get_logger(__name__)


# --- State --------------------------------------------------------------------


class AgentState(TypedDict, total=False):
    """Shared state passed between LangGraph nodes."""

    # Inputs (set by caller)
    source_format: SourceFormat
    source_payload: Any
    target_profile: str
    target_resource_type: str
    fhir_version: str
    max_iterations: int

    # Working state (populated by nodes)
    source_schema: SourceSchema
    mapping: MappingSpec | None
    transformed_resource: dict[str, Any] | None
    last_validation: ValidationReport | None
    iteration: int
    history: list[str]
    error: str | None
    done: bool


# --- LLM abstraction ----------------------------------------------------------


class LLMClient(Protocol):
    """Pluggable LLM interface for the agent's reasoning steps."""

    async def propose_mapping(self, state: AgentState) -> MappingSpec: ...

    async def generate_code(self, state: AgentState) -> str: ...

    async def reflect(self, state: AgentState) -> str: ...


class StubLLMClient:
    """Deterministic LLM stub used in tests and local smoke runs.

    Produces a trivial pass-through mapping that copies the entire payload
    into the FHIR resource under the target resourceType. Reflection just
    summarises the validator output.
    """

    async def propose_mapping(self, state: AgentState) -> MappingSpec:
        target_type = state.get("target_resource_type", "Patient")
        src = state.get("source_schema") or SourceSchema(format=SourceFormat.JSON, name="src")
        return MappingSpec(
            source_schema_name=src.name,
            target_profile=state.get("target_profile", ""),
            target_resource_type=target_type,
            fhir_version=state.get("fhir_version", "4.0.1"),
            mappings=[FieldMapping(source_path="$", fhir_path=target_type, confidence=0.5)],
            iteration=state.get("iteration", 0),
        )

    async def generate_code(self, state: AgentState) -> str:
        target_type = state.get("target_resource_type", "Patient")
        # Trivial pass-through transform; safe under the AST allow-list.
        return (
            "def transform(payload):\n"
            f"    return {{'resourceType': {target_type!r}, 'source': payload}}\n"
        )

    async def reflect(self, state: AgentState) -> str:
        report = state.get("last_validation")
        if report is None:
            return "no validation report"
        return f"errors={report.error_count} warnings={report.warning_count}"


def _default_llm() -> LLMClient:
    """Return the production LLM client (with Router), or fall back to the stub."""
    try:
        from fhir_mapping_agent.settings import settings

        if not settings.openai_api_key:
            return StubLLMClient()
        from fhir_mapping_agent.agent.llm_openai import OpenAILLMClient
        from fhir_mapping_agent.agent.router import Router

        return OpenAILLMClient(router=Router.from_settings())
    except Exception as e:  # pragma: no cover - defensive
        log.warning("llm_fallback_to_stub", error=str(e))
        return StubLLMClient()


# --- Nodes --------------------------------------------------------------------


async def analyze_node(state: AgentState) -> dict[str, Any]:
    """Infer / refine the source schema from the raw payload."""
    with span("analyze", iteration=state.get("iteration", 0)):
        # LangGraph serialises state as plain dicts between nodes; the
        # source_format value may arrive as a string (e.g. "csv") rather
        # than the SourceFormat enum. Coerce explicitly to be safe.
        raw_fmt = state.get("source_format", SourceFormat.JSON)
        fmt = SourceFormat(raw_fmt) if isinstance(raw_fmt, str) else raw_fmt
        payload = state.get("source_payload")
        raw = payload if isinstance(payload, str) else str(payload)
        src_schema = schema.introspect(fmt, raw, name=f"{fmt.value}_input")
        history = list(state.get("history", []))
        history.append(f"analyze: format={fmt.value} fields={len(src_schema.fields)}")
        return {
            "source_schema": src_schema,
            "iteration": state.get("iteration", 0),
            "history": history,
            "max_iterations": state.get("max_iterations", 5),
            "done": False,
        }


def _propose_factory(llm: LLMClient):
    async def propose_mapping_node(state: AgentState) -> dict[str, Any]:
        with span("propose_mapping", iteration=state.get("iteration", 0)):
            spec = await llm.propose_mapping(state)
            spec.iteration = state.get("iteration", 0)
            history = list(state.get("history", []))
            history.append(f"propose_mapping: {len(spec.mappings)} field(s)")
            return {"mapping": spec, "history": history}

    return propose_mapping_node


def _generate_factory(llm: LLMClient):
    async def generate_code_node(state: AgentState) -> dict[str, Any]:
        with span("generate_code", iteration=state.get("iteration", 0)):
            history = list(state.get("history", []))
            mapping = state.get("mapping")
            try:
                code = await llm.generate_code(state)
            except Exception as e:
                # Includes UnsafeCodeError from the guardrails pre-flight check.
                # Treat as "no code"; downstream nodes will record a fatal
                # validation issue and the loop can retry with a new mapping.
                history.append(f"generate_code: rejected ({type(e).__name__}: {e})")
                if mapping is not None:
                    mapping.generated_code = ""
                return {"mapping": mapping, "history": history, "error": str(e)}
            if mapping is not None:
                mapping.generated_code = code
            history.append(f"generate_code: {len(code)} chars")
            return {"mapping": mapping, "history": history}

    return generate_code_node


async def run_sandbox_node(state: AgentState) -> dict[str, Any]:
    with span("run_sandbox", iteration=state.get("iteration", 0)):
        mapping = state.get("mapping")
        history = list(state.get("history", []))
        if mapping is None or not mapping.generated_code:
            history.append("run_sandbox: skipped (no code)")
            return {
                "transformed_resource": None,
                "error": "no generated code",
                "history": history,
            }
        # source_payload may arrive as a JSON string (from the API) or already
        # a dict (from direct callers / tests). Normalise to dict so the sandbox
        # receives a proper Python object, not a double-encoded JSON string.
        import json as _json  # local import — only stdlib, safe here

        raw_payload = state.get("source_payload")
        if isinstance(raw_payload, str):
            try:
                payload = _json.loads(raw_payload)
            except Exception:
                payload = raw_payload  # leave as-is; sandbox will error meaningfully
        else:
            payload = raw_payload
        try:
            result = await sandbox.execute(mapping.generated_code, payload)
            history.append(f"run_sandbox: ok resourceType={result.get('resourceType')}")
            return {"transformed_resource": result, "error": None, "history": history}
        except sandbox.SandboxError as e:
            history.append(f"run_sandbox: error {e}")
            return {"transformed_resource": None, "error": str(e), "history": history}


async def validate_node(state: AgentState) -> dict[str, Any]:
    with span("validate", iteration=state.get("iteration", 0)):
        history = list(state.get("history", []))
        resource = state.get("transformed_resource")
        profile = state.get("target_profile", "")
        if resource is None:
            report = ValidationReport(
                profile=profile,
                resource_type=state.get("target_resource_type", "Unknown"),
                is_conformant=False,
                issues=[
                    ValidationIssue(
                        severity=ValidationSeverity.FATAL,
                        code="sandbox-failed",
                        location=None,
                        message=state.get("error") or "no transformed resource",
                    )
                ],
            )
        else:
            report = await validator.validate(
                resource,
                profile,
                fhir_version=state.get("fhir_version", "4.0.1"),
            )
        history.append(
            f"validate: conformant={report.is_conformant} "
            f"errors={report.error_count} warnings={report.warning_count}"
        )
        return {"last_validation": report, "history": history}


def _reflect_factory(llm: LLMClient):
    async def reflect_node(state: AgentState) -> dict[str, Any]:
        with span("reflect", iteration=state.get("iteration", 0)):
            report = state.get("last_validation")
            iteration = state.get("iteration", 0) + 1
            max_iter = state.get("max_iterations", 5)
            history = list(state.get("history", []))
            done = bool(report and report.is_conformant) or iteration >= max_iter
            if not done:
                note = await llm.reflect(state)
                history.append(f"reflect[{iteration}]: {note}")
            else:
                reason = "conformant" if report and report.is_conformant else "max_iterations"
                history.append(f"reflect[{iteration}]: stop ({reason})")
            return {"iteration": iteration, "done": done, "history": history}

    return reflect_node


def _route_after_reflect(state: AgentState) -> str:
    return "END" if state.get("done") else "propose_mapping"


# --- Graph builder ------------------------------------------------------------


def build_graph(llm: LLMClient | None = None):
    """Compile the LangGraph state machine. Pass `llm` to override the default."""
    client = llm or _default_llm()

    g: StateGraph = StateGraph(AgentState)
    g.add_node("analyze", analyze_node)
    g.add_node("propose_mapping", _propose_factory(client))
    g.add_node("generate_code", _generate_factory(client))
    g.add_node("run_sandbox", run_sandbox_node)
    g.add_node("validate", validate_node)
    g.add_node("reflect", _reflect_factory(client))

    g.add_edge(START, "analyze")
    g.add_edge("analyze", "propose_mapping")
    g.add_edge("propose_mapping", "generate_code")
    g.add_edge("generate_code", "run_sandbox")
    g.add_edge("run_sandbox", "validate")
    g.add_edge("validate", "reflect")
    g.add_conditional_edges(
        "reflect",
        _route_after_reflect,
        {"END": END, "propose_mapping": "propose_mapping"},
    )

    return g.compile()


async def run_mapping(
    source_format: SourceFormat,
    source_payload: Any,
    target_profile: str,
    target_resource_type: str,
    *,
    fhir_version: str = "4.0.1",
    max_iterations: int = 5,
    llm: LLMClient | None = None,
    router: Any | None = None,
) -> AgentState:
    """One-shot helper: build the graph, invoke it, return the final state.

    Parameters
    ----------
    router:
        Optional :class:`~fhir_mapping_agent.agent.router.Router` injected for
        tests. When provided, it overrides the router baked into the LLM client
        so tests can inspect cost tracking. Ignored when *llm* is a stub.
    """
    if llm is None and router is not None:
        # Wire the provided router into a fresh OpenAI client.
        try:
            from fhir_mapping_agent.agent.llm_openai import OpenAILLMClient

            llm = OpenAILLMClient(router=router)
        except Exception:  # pragma: no cover
            pass
    graph = build_graph(llm)
    initial: AgentState = {
        "source_format": source_format,
        "source_payload": source_payload,
        "target_profile": target_profile,
        "target_resource_type": target_resource_type,
        "fhir_version": fhir_version,
        "max_iterations": max_iterations,
        "iteration": 0,
        "history": [],
    }
    with trace(
        "agent_run",
        target_profile=target_profile,
        target_resource_type=target_resource_type,
        fhir_version=fhir_version,
        max_iterations=max_iterations,
    ):
        final = await graph.ainvoke(initial, {"recursion_limit": max(50, max_iterations * 10)})
    _obs_flush()
    return final  # type: ignore[return-value]
