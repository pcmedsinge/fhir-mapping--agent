"""FHIR Mapping Agent — Streamlit demo.

Run:
    HAPI_VALIDATOR_URL="" uvicorn fhir_mapping_agent.api.main:app --port 8000 &
    streamlit run demo/app.py
"""

from __future__ import annotations

import json
import time

import requests
import streamlit as st

API_BASE = "http://localhost:8000"

# ---------------------------------------------------------------------------
# Pre-built examples
# ---------------------------------------------------------------------------

EXAMPLES = {
    "🏥  Patient — CSV row (Epic/Cerner export)": {
        "description": (
            "A flat CSV row as exported from a typical EHR. "
            "Field names are internal codes (PT_LAST_NM, PT_DOB, PT_GENDER). "
            "The agent renames fields, converts the date format MM/DD/YYYY → YYYY-MM-DD, "
            "maps 'F'/'M' to 'female'/'male', and wraps the MRN in an identifier."
        ),
        "source_format": "csv",
        "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
        "payload": {
            "PT_LAST_NM": "Smith",
            "PT_FIRST_NM": "Jane",
            "PT_MIDDLE_NM": "Marie",
            "PT_DOB": "01/15/1985",
            "PT_GENDER": "F",
            "PT_MRN": "MRN-12345",
            "PT_PHONE": "555-0142",
            "PT_EMAIL": "jane.smith@example.com",
        },
    },
    "🧪  Lab Result — HbA1c with LOINC + UCUM": {
        "description": (
            "A lab result row from an LIS (Laboratory Information System). "
            "The agent maps the result to FHIR Observation, attaches the LOINC code 4548-4, "
            "applies UCUM units, sets reference range bounds, and links the patient MRN."
        ),
        "source_format": "csv",
        "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-observation-lab",
        "payload": {
            "LAB_ORDER_ID": "ORD-99821",
            "PATIENT_MRN": "MRN-12345",
            "TEST_NAME": "Hemoglobin A1c",
            "TEST_LOINC": "4548-4",
            "RESULT_VALUE": "6.8",
            "RESULT_UNIT": "%",
            "RESULT_UCUM": "%",
            "REFERENCE_RANGE_LOW": "4.0",
            "REFERENCE_RANGE_HIGH": "5.6",
            "RESULT_STATUS": "F",
            "COLLECTED_AT": "2026-03-12T08:30:00Z",
            "RESULTED_AT": "2026-03-12T14:15:00Z",
        },
    },
    "🔧  Patient — Unmapped field (custom extension)": {
        "description": (
            "A patient row with a field (PT_PREF_CONTACT_TIME) that has no standard FHIR mapping. "
            "The agent preserves it as a FHIR extension under a custom namespace rather than "
            "silently dropping it — critical for real-world migrations where no data can be lost."
        ),
        "source_format": "csv",
        "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
        "payload": {
            "PT_LAST_NM": "Doe",
            "PT_FIRST_NM": "John",
            "PT_DOB": "07/22/1972",
            "PT_GENDER": "M",
            "PT_MRN": "MRN-67890",
            "PT_PREF_CONTACT_TIME": "evening",
        },
    },
    "📋  HL7v2 ADT^A01 — Admit message": {
        "description": (
            "A raw HL7v2 pipe-delimited ADT (Admit/Discharge/Transfer) message — the format "
            "that has been the healthcare data standard since 1987 and is still running in "
            "thousands of hospitals today. The agent parses the segments, extracts PID fields, "
            "and maps to a FHIR Patient resource."
        ),
        "source_format": "hl7v2",
        "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
        "payload": (
            "MSH|^~\\&|EPIC|HOSPITAL|FHIR_GW|HL7|20260312083000||ADT^A01|MSG-0042|P|2.5\r"
            "PID|1||MRN-54321^^^HOSPITAL^MR||Williams^Robert^James||19680904|M|||"
            "123 Elm St^^Springfield^IL^62701||555-0199^^^PRN^PH|||M||ACC-001\r"
            "PV1|1|I|ICU^101^A^HOSPITAL|||||||Cardiology"
        ),
    },
}

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="FHIR Mapping Agent",
    page_icon="🏥",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

with st.sidebar:
    st.title("🏥 FHIR Mapping Agent")
    st.caption("Autonomous LLM agent — healthcare data → FHIR R4")
    st.divider()

    st.markdown(
        """
**What this does**

Takes raw healthcare data in any format — EHR CSV exports, HL7v2 messages, 
LIS lab results — and autonomously maps it to a conformant FHIR R4 resource.

No hand-written mapping rules. No ETL developer needed.

---

**How it works**

1. **Analyse** — infer source schema and field types
2. **Propose** — generate a mapping plan  
3. **Generate** — write Python transform code
4. **Execute** — run code in an isolated sandbox
5. **Validate** — check output against the FHIR profile
6. **Reflect** — fix errors and retry (up to 3×)

---

**Formats supported**

- CSV / flat JSON (EHR exports)
- HL7v2 pipe-delimited messages
- Any structured JSON object

---
"""
    )
    st.caption("Powered by GPT-4o-mini · LangGraph · FastAPI")

# ---------------------------------------------------------------------------
# Check API health
# ---------------------------------------------------------------------------


@st.cache_data(ttl=5)
def _check_health() -> bool:
    try:
        r = requests.get(f"{API_BASE}/health", timeout=3)
        return r.status_code == 200
    except Exception:
        return False


if not _check_health():
    st.error(
        "⚠️ Agent API is not running. Start it with:\n\n"
        "```bash\n"
        "HAPI_VALIDATOR_URL=\"\" uv run uvicorn fhir_mapping_agent.api.main:app --port 8000\n"
        "```",
        icon="🔴",
    )
    st.stop()

# ---------------------------------------------------------------------------
# Main layout
# ---------------------------------------------------------------------------

st.header("FHIR Mapping Agent — Live Demo")
st.markdown(
    "Select an example below, or paste your own data. "
    "The agent will autonomously generate and execute a FHIR mapping."
)

# Example picker
example_name = st.selectbox(
    "Choose an example",
    options=list(EXAMPLES.keys()),
    index=0,
)

example = EXAMPLES[example_name]

# Show description
st.info(example["description"])

# Two columns: source input | controls
col_src, col_ctrl = st.columns([3, 1])

with col_src:
    st.subheader("Source data")
    payload_val = example["payload"]
    if isinstance(payload_val, str):
        # HL7v2 raw string — show as text
        raw_display = payload_val.replace("\r", "\n")
        source_text = st.text_area(
            "Payload",
            value=raw_display,
            height=220,
            label_visibility="collapsed",
        )
        payload_to_send = source_text.replace("\n", "\r")
    else:
        source_json = st.text_area(
            "Payload (JSON)",
            value=json.dumps(payload_val, indent=2),
            height=220,
            label_visibility="collapsed",
        )
        try:
            payload_to_send = json.loads(source_json)
        except json.JSONDecodeError:
            st.error("Invalid JSON — fix before running")
            payload_to_send = None

with col_ctrl:
    st.subheader("Target")
    st.text_input(
        "FHIR Profile",
        value=example["target_profile"].split("/")[-1],
        disabled=True,
    )
    st.text_input("Format", value=example["source_format"].upper(), disabled=True)
    st.write("")
    run_btn = st.button("▶  Run Agent", type="primary", use_container_width=True)

st.divider()

# ---------------------------------------------------------------------------
# Run agent
# ---------------------------------------------------------------------------


def _submit_job(source_format: str, payload, target_profile: str) -> str:
    body = {
        "source_format": source_format,
        "source_payload": json.dumps(payload) if not isinstance(payload, str) else payload,
        "target_profile": target_profile,
        "max_iterations": 3,
    }
    r = requests.post(f"{API_BASE}/map", json=body, timeout=10)
    r.raise_for_status()
    return r.json()["job_id"]


def _poll_job(job_id: str, timeout: int = 120) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = requests.get(f"{API_BASE}/jobs/{job_id}", timeout=5)
        data = r.json()
        if data["status"] in ("completed", "failed"):
            return data
        time.sleep(2)
    raise TimeoutError(f"Job {job_id} did not finish in {timeout}s")


if run_btn and payload_to_send is not None:
    with st.spinner("Agent is running… (usually 20–45 seconds)"):
        try:
            job_id = _submit_job(
                example["source_format"],
                payload_to_send,
                example["target_profile"],
            )
            result_data = _poll_job(job_id)
        except Exception as exc:
            st.error(f"Error: {exc}")
            st.stop()

    result = result_data.get("result") or {}
    fhir_resource = result.get("transformed_resource")
    history = result.get("history", [])
    error = result_data.get("error") or result.get("error")

    # ---- Results layout ----
    res_left, res_right = st.columns(2)

    with res_left:
        st.subheader("FHIR Output")
        if fhir_resource:
            resource_type = fhir_resource.get("resourceType", "Resource")
            is_conformant = result.get("is_conformant", False)
            iterations = result.get("iterations", "?")

            badge = "🟡 Validator offline" if not is_conformant else "✅ Conformant"
            st.markdown(
                f"**{resource_type}** &nbsp;|&nbsp; {badge} &nbsp;|&nbsp; "
                f"{iterations} iteration(s)"
            )
            st.json(fhir_resource)
        elif error:
            st.error(f"Agent failed: {error}")
        else:
            st.warning("No resource produced.")

    with res_right:
        st.subheader("Agent Reasoning")
        if history:
            for i, step in enumerate(history):
                parts = step.split(":", 1)
                node = parts[0].strip()
                detail = parts[1].strip() if len(parts) > 1 else ""

                icon_map = {
                    "analyze": "🔍",
                    "propose_mapping": "📐",
                    "generate_code": "💻",
                    "run_sandbox": "▶",
                    "validate": "✅",
                    "reflect": "🔄",
                }
                icon = next((v for k, v in icon_map.items() if node.startswith(k)), "•")

                with st.expander(f"{icon} **{node}** — {detail[:80]}", expanded=(i < 6)):
                    if len(detail) > 80:
                        st.markdown(detail)
        else:
            st.info("No history available.")
