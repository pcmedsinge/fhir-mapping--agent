#!/usr/bin/env bash
# stop.sh — Stop the FHIR Mapping Agent demo
set -e

echo "→ Stopping Streamlit (port 8501)…"
pkill -f "streamlit run" 2>/dev/null && echo "   Streamlit stopped ✓" || echo "   Streamlit was not running"

echo "→ Stopping API (port 8000)…"
pkill -f "uvicorn fhir_mapping_agent" 2>/dev/null && echo "   API stopped ✓" || echo "   API was not running"
