# FHIR Mapping Agent

Production-grade AI agent that autonomously maps healthcare data into conformant FHIR resources.

> **Status**: Phase 1.1 — Foundation scaffold. See [PORTFOLIO_PLAN.md](../AIAgentProject_1/PORTFOLIO_PLAN.md) (Project P1) for the roadmap.

## What it does

Given a source schema/sample (HL7v2, custom JSON, CSV) and a target FHIR profile (e.g., US Core Patient), the agent autonomously:

1. **Analyzes** the source structure
2. **Proposes** field-level mappings
3. **Generates** Python transform code
4. **Runs** code in a sandbox on sample data
5. **Validates** output against the target FHIR profile (HAPI validator)
6. **Reflects** on validation errors and re-plans
7. Loops until conformant or budget exhausted

## Why an agent (not a single LLM call)

Multi-step, iterative, tool-using, self-correcting loop with hundreds of fields, terminology lookups (LOINC/SNOMED), and validation feedback that requires re-planning.

## Tech stack

| Concern | Choice |
|---|---|
| Agent framework | LangGraph (no `langchain` umbrella) |
| API | FastAPI async |
| Models | GPT-4o-mini default; GPT-4o for code-gen; o3-mini for reflection |
| Observability | LangFuse |
| Validator | HAPI FHIR validator (sidecar container) |
| Package mgmt | `uv` |
| Deploy | Docker → Azure Container Apps |

## Quick start

```bash
# Install uv if needed: curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync --extra dev
uv run pre-commit install

# Run the API
uv run uvicorn fhir_mapping_agent.api.main:app --reload

# Run tests
uv run pytest
```

Then visit http://localhost:8000/docs.

## Repo layout

```
src/fhir_mapping_agent/
├── agent/         # LangGraph state machine (Phase 1.2)
├── api/           # FastAPI app + routes
├── models/        # Pydantic schemas (source, mapping, validation)
├── tools/         # Agent tools: schema, validator, sandbox, terminology
└── settings.py    # Config via pydantic-settings

tests/             # pytest unit + integration tests
fixtures/          # Synthetic source samples & expected FHIR outputs
eval/              # Eval harness (Phase 1.3)
```

## Phases

- [x] **1.1** — Foundation: scaffold, models, tool stubs, FastAPI, Docker, CI
- [ ] **1.2** — Agent core: LangGraph state machine, sandboxed exec, critic
- [ ] **1.3** — Hardening: LangFuse, eval harness, model router, guardrails
- [ ] **1.4** — Ship: Streamlit demo, Azure deploy, blog post

## License

AGPL-3.0-or-later. See [LICENSE](LICENSE).
