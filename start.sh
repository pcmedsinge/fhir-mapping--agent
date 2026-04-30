#!/usr/bin/env bash
# start.sh — Launch the FHIR Mapping Agent demo locally
# Usage: ./start.sh
# Requires: uv, Python 3.12+, .env with OPENAI_API_KEY

set -e
cd "$(dirname "$0")"

# ── 1. Check prerequisites ────────────────────────────────────────────────────

if [[ ! -f .env ]]; then
  echo "ERROR: .env file not found."
  echo "  Copy .env.example to .env and set OPENAI_API_KEY."
  exit 1
fi

if ! command -v uv &>/dev/null; then
  echo "ERROR: 'uv' not found. Install with:  curl -Ls https://astral.sh/uv/install.sh | sh"
  exit 1
fi

# ── 2. Load environment variables ────────────────────────────────────────────

set -a
# shellcheck disable=SC1091
source .env
set +a

# ── 3. Install / sync dependencies ───────────────────────────────────────────

echo "→ Syncing dependencies…"
uv sync --extra demo --quiet

# ── 4. Start FastAPI (background) ────────────────────────────────────────────

echo "→ Starting API on http://localhost:8000 …"
HAPI_VALIDATOR_URL="" \
  uv run uvicorn fhir_mapping_agent.api.main:app \
    --host 0.0.0.0 --port 8000 \
    > /tmp/fhir-api.log 2>&1 &
API_PID=$!

# Wait for API to be ready (up to 15 s)
for i in $(seq 1 15); do
  if curl -sf http://localhost:8000/health &>/dev/null; then
    echo "   API ready ✓"
    break
  fi
  sleep 1
done

# ── 5. Start Streamlit demo ───────────────────────────────────────────────────

echo "→ Starting demo on http://localhost:8501 …"
uv run streamlit run demo/app.py \
  --server.port 8501 \
  --server.headless true \
  --browser.gatherUsageStats false

# Cleanup API on exit
kill "$API_PID" 2>/dev/null || true
