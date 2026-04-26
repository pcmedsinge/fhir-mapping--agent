# FHIR Mapping Agent

> Production-grade AI agent that autonomously maps healthcare data into conformant FHIR resources.

[![CI](https://github.com/your-org/fhir-mapping-agent/actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/downloads/)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-green.svg)](LICENSE)

**Live API**: `https://fhirmap-api-dev.<your-region>.azurecontainerapps.io/docs`
_(deploy with `infra/main.bicep` + `.github/workflows/deploy.yml`)_

---

## What it does

Given a source schema/sample (HL7v2, custom JSON, CSV) and a target FHIR profile (e.g., US Core Patient), the agent autonomously:

1. **Analyzes** the source structure — infers schema, field types, cardinality
2. **Proposes** field-level mappings — FHIR path for every source field
3. **Generates** Python transform code — sandboxed, AST-validated
4. **Runs** the transform on sample data in an isolated sandbox
5. **Validates** output against the FHIR profile via HAPI validator
6. **Reflects** on validation errors, revises the mapping, and loops
7. Stops when conformant or max iterations reached

## Architecture

```mermaid
flowchart TD
    Client["Client\n(curl / /docs)"]
    API["FastAPI\nPOST /map → 202 job_id\nGET /jobs/{id}"]
    Store["In-memory\nJobStore"]
    Agent["LangGraph Agent"]
    LangFuse["LangFuse\n(traces, cost, latency)"]

    subgraph Agent
        direction LR
        A[analyze] --> B[propose_mapping]
        B --> C[generate_code]
        C --> D[run_sandbox]
        D --> E[validate]
        E --> F{reflect}
        F -->|not conformant| B
        F -->|done| END([end])
    end

    subgraph Tools
        T1[schema introspector]
        T2[HAPI validator]
        T3[AST sandbox]
        T4[terminology lookup]
    end

    Client -->|POST /map| API
    API -->|asyncio.Task| Store
    Store --> Agent
    Agent --> Tools
    Agent --> LangFuse
    API -->|GET /jobs/{id}| Store
```

## Eval results (offline, StubLLM, no HAPI)

| Metric | Value |
|---|---|
| Fixtures run | 3 / 3 |
| Avg iterations | 2–3 |
| Avg latency | < 1 s (stub) |
| Conformance (HAPI live) | requires HAPI sidecar |
| CI gate threshold | 0 % (offline) → raise to 85 % for live eval |

Run the eval harness locally:

```bash
# With HAPI running (docker-compose up hapi-validator):
uv run python -m fhir_mapping_agent.eval.runner \
    --fixtures-dir fixtures/eval \
    --threshold 0.85

# Offline / CI mode (no LLM, no HAPI):
uv run python -m fhir_mapping_agent.eval.runner \
    --fixtures-dir fixtures/eval \
    --no-llm-judge \
    --skip-fixture-validation \
    --threshold 0.0
```

## Quick start

```bash
# 1. Clone & install
git clone https://github.com/your-org/fhir-mapping-agent
cd fhir-mapping-agent
uv sync --extra dev

# 2. Set env vars (copy .env.example → .env, then fill in)
cp .env.example .env   # add OPENAI_API_KEY at minimum

# 3. Start the stack (API + HAPI validator)
docker compose up

# 4. Try it
curl -s http://localhost:8000/health | python3 -m json.tool
```

Then visit **http://localhost:8000/docs** for the Swagger UI.

## API usage

### Submit a mapping job

```bash
curl -s -X POST http://localhost:8000/map \
  -H "Content-Type: application/json" \
  -d '{
    "source_format": "csv",
    "source_payload": "first_name,last_name,dob\nJane,Doe,1990-01-15",
    "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
    "target_resource_type": "Patient",
    "max_iterations": 3
  }'
```

Response (HTTP 202):
```json
{
  "job_id": "3f2a1b4c-...",
  "status": "running",
  "poll_url": "/jobs/3f2a1b4c-..."
}
```

### Poll for result

```bash
curl -s http://localhost:8000/jobs/3f2a1b4c-... | python3 -m json.tool
```

When complete, `status` is `"completed"` and `result.transformed_resource` contains the FHIR resource.

### Auth (production)

When `API_KEY` is set, pass `X-API-Key: <key>` on every non-health request.

## Tech stack

| Concern | Choice |
|---|---|
| Agent framework | LangGraph (state machine, no `langchain` umbrella) |
| LLMs | GPT-4o-mini (propose/reflect), GPT-4o (code-gen) |
| Observability | LangFuse v4 (traces, cost, latency) |
| Validator | HAPI FHIR validator (sidecar container) |
| API | FastAPI async — auth, rate limiting, async job queue |
| Package mgmt | `uv` |
| Deploy | Docker → Azure Container Apps (scale-to-zero) |

## Repo layout

```
src/fhir_mapping_agent/
├── agent/            # LangGraph state machine + router + guardrails
│   ├── graph.py      # 6-node state machine
│   ├── guardrails.py # Prompt-injection defense
│   ├── llm_openai.py # OpenAI LLM client
│   └── router.py     # Per-node model selection + cost cap
├── api/
│   ├── main.py       # FastAPI app (POST /map, GET /jobs/{id}, POST /validate)
│   ├── jobs.py       # In-memory async job store
│   ├── auth.py       # X-API-Key auth dependency
│   └── ratelimit.py  # Sliding-window rate limiter
├── eval/             # Eval harness (loader, scoring, LLM judge, runner CLI)
├── models/           # Pydantic schemas
├── observability/    # LangFuse v4 wrapper (no-op when keys absent)
├── tools/            # schema, validator, sandbox, terminology
└── settings.py

tests/                # 179 tests (unit + integration)
fixtures/eval/        # Gold-set fixture pairs (source → expected FHIR)
infra/                # Azure Bicep template + parameters
.github/workflows/
├── ci.yml            # lint + tests + offline eval smoke
└── deploy.yml        # build → push ACR → deploy Container App
```

## Deploy to Azure

```bash
# One-time setup
az group create -n fhir-mapping-agent-rg -l eastus
az deployment group create \
  --resource-group fhir-mapping-agent-rg \
  --template-file infra/main.bicep \
  --parameters @infra/parameters.json \
  --parameters apiKey=<secret> openaiApiKey=<key>
```

For automated deploys on push to `main`, configure the secrets listed in
`.github/workflows/deploy.yml` under repository Settings → Secrets.

## License

AGPL-3.0-or-later. See [LICENSE](LICENSE).

