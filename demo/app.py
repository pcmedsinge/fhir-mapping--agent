"""FHIR Mapping Agent — compact Streamlit demo.

Run:
    HAPI_VALIDATOR_URL="" uv run uvicorn fhir_mapping_agent.api.main:app --port 8000 &
    uv run streamlit run demo/app.py --server.port 8501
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
    "🏥 Patient — CSV / EHR export": {
        "hint": "EHR field codes → FHIR names, date format, gender code, MRN identifier",
        "source_format": "csv",
        "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
        "payload": {
            "PT_LAST_NM": "Smith", "PT_FIRST_NM": "Jane", "PT_MIDDLE_NM": "Marie",
            "PT_DOB": "01/15/1985", "PT_GENDER": "F", "PT_MRN": "MRN-12345",
            "PT_PHONE": "555-0142", "PT_EMAIL": "jane.smith@example.com",
        },
    },
    "🧪 Lab Result — HbA1c (LOINC + UCUM)": {
        "hint": "LOINC code 4548-4, UCUM units, reference range, patient link",
        "source_format": "csv",
        "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-observation-lab",
        "payload": {
            "LAB_ORDER_ID": "ORD-99821", "PATIENT_MRN": "MRN-12345",
            "TEST_NAME": "Hemoglobin A1c", "TEST_LOINC": "4548-4",
            "RESULT_VALUE": "6.8", "RESULT_UNIT": "%", "RESULT_UCUM": "%",
            "REFERENCE_RANGE_LOW": "4.0", "REFERENCE_RANGE_HIGH": "5.6",
            "RESULT_STATUS": "F", "COLLECTED_AT": "2026-03-12T08:30:00Z",
            "RESULTED_AT": "2026-03-12T14:15:00Z",
        },
    },
    "🔧 Patient — Unmapped field → extension": {
        "hint": "PT_PREF_CONTACT_TIME has no FHIR mapping — agent preserves it as a custom extension",
        "source_format": "csv",
        "target_profile": "http://hl7.org/fhir/us/core/StructureDefinition/us-core-patient",
        "payload": {
            "PT_LAST_NM": "Doe", "PT_FIRST_NM": "John",
            "PT_DOB": "07/22/1972", "PT_GENDER": "M",
            "PT_MRN": "MRN-67890", "PT_PREF_CONTACT_TIME": "evening",
        },
    },
    "📋 HL7v2 ADT^A01 — Admit message (1987 format)": {
        "hint": "Pipe-delimited PID segments still running in thousands of hospitals today",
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
# Page config + CSS overrides
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="FHIR Mapping Agent",
    page_icon="🏥",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
      .block-container { padding-top: 1rem !important; padding-bottom: 0.5rem !important; }
      h1 { margin-bottom: 0.2rem !important; font-size: 1.4rem !important; }
      h2, h3 { margin-top: 0.4rem !important; margin-bottom: 0.2rem !important; font-size: 1.05rem !important; }
      .stAlert { padding: 0.4rem 0.8rem !important; font-size: 0.85rem !important; }
      .stSelectbox label { font-size: 0.85rem !important; margin-bottom: 0 !important; }
      .stTextArea { margin-top: 0 !important; }
      .stJson { font-size: 0.8rem !important; }
      .streamlit-expanderHeader { font-size: 0.85rem !important; padding: 0.3rem 0.5rem !important; }
      div[data-testid="stExpander"] { border: none !important; }
    </style>
    """,
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------------------
# Collapsed sidebar
# ---------------------------------------------------------------------------

with st.sidebar:
    st.markdown("### 🏥 FHIR Mapping Agent")
    st.caption("Autonomous LLM agent — any healthcare format → FHIR R4")
    st.markdown(
        "**Pipeline:** Analyse → Propose → Generate code → "
        "Execute in sandbox → Validate → Reflect & retry\n\n"
        "**Formats:** CSV, JSON, HL7v2\n\n"
        "**Powered by:** GPT-4o-mini · LangGraph · FastAPI"
    )

# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------


@st.cache_data(ttl=5)
def _check_health() -> bool:
    try:
        return requests.get(f"{API_BASE}/health", timeout=3).status_code == 200
    except Exception:
        return False


if not _check_health():
    st.error(
        "API not running — start with: "
        "`HAPI_VALIDATOR_URL='' uv run uvicorn fhir_mapping_agent.api.main:app --port 8000`",
        icon="🔴",
    )
    st.stop()

# ---------------------------------------------------------------------------
# Title row
# ---------------------------------------------------------------------------

title_col, badge_col = st.columns([8, 2])
with title_col:
    st.markdown(
        "## 🏥 FHIR Mapping Agent &nbsp; "
        "<span style='font-size:0.8rem;color:gray'>Live Demo</span>",
        unsafe_allow_html=True,
    )
with badge_col:
    st.success("API online", icon="🟢")

# ---------------------------------------------------------------------------
# Controls row
# ---------------------------------------------------------------------------

pick_col, fmt_col, btn_col = st.columns([5, 1, 1])

with pick_col:
    example_name = st.selectbox("Example", options=list(EXAMPLES.keys()), label_visibility="collapsed")

example = EXAMPLES[example_name]

with fmt_col:
    st.markdown(
        f"<div style='padding:6px 0;font-size:0.8rem;color:gray'>"
        f"<b>{example['source_format'].upper()}</b><br>"
        f"{example['target_profile'].split('/')[-1][:22]}</div>",
        unsafe_allow_html=True,
    )

with btn_col:
    run_btn = st.button("▶ Run", type="primary", use_container_width=True)

st.caption(f"💡 {example['hint']}")

# ---------------------------------------------------------------------------
# Three-column layout: source | FHIR output | agent steps
# ---------------------------------------------------------------------------

src_col, out_col, trace_col = st.columns([2, 2, 2])

payload_val = example["payload"]

with src_col:
    st.markdown("**Source data**")
    if isinstance(payload_val, str):
        raw_display = payload_val.replace("\r", "\n")
        source_text = st.text_area("hl7", value=raw_display, height=160, label_visibility="collapsed")
        payload_to_send = source_text.replace("\n", "\r")
    else:
        source_json = st.text_area(
            "json", value=json.dumps(payload_val, indent=2),
            height=160, label_visibility="collapsed",
        )
        try:
            payload_to_send = json.loads(source_json)
        except json.JSONDecodeError:
            st.error("Invalid JSON")
            payload_to_send = None

out_placeholder = out_col.empty()
trace_placeholder = trace_col.empty()

with out_placeholder.container():
    st.markdown("**FHIR output**")
    st.caption("Click ▶ Run to map this data")

with trace_placeholder.container():
    st.markdown("**Agent steps**")
    st.caption("Reasoning trace will appear here")

# ---------------------------------------------------------------------------
# API helpers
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


# ---------------------------------------------------------------------------
# Run agent
# ---------------------------------------------------------------------------

if run_btn and payload_to_send is not None:
    with st.spinner("Agent running… ~20–40 s"):
        try:
            job_id = _submit_job(example["source_format"], payload_to_send, example["target_profile"])
            result_data = _poll_job(job_id)
        except Exception as exc:
            st.error(f"Error: {exc}")
            st.stop()

    result = result_data.get("result") or {}
    fhir_resource = result.get("transformed_resource")
    history = result.get("history", [])
    error = result_data.get("error") or result.get("error")
    is_conformant = result.get("is_conformant", False)
    iterations = result.get("iterations", "?")

    ICON = {
        "analyze": "🔍", "propose_mapping": "📐", "generate_code": "💻",
        "run_sandbox": "▶", "validate": "✅", "reflect": "🔄",
    }

    with out_placeholder.container():
        st.markdown("**FHIR output**")
        badge = "🟡 validator offline" if not is_conformant else "✅ conformant"
        st.caption(f"{result.get('target_resource_type','?')} · {badge} · {iterations} iteration(s)")
        if fhir_resource:
            st.json(fhir_resource, expanded=2)
        elif error:
            st.error(f"Agent failed: {error}")
        else:
            st.warning("No resource produced.")

    with trace_placeholder.container():
        st.markdown("**Agent steps**")
        for step in history:
            parts = step.split(":", 1)
            node = parts[0].strip()
            detail = parts[1].strip() if len(parts) > 1 else ""
            icon = next((v for k, v in ICON.items() if node.startswith(k)), "•")
            if len(detail) > 60:
                with st.expander(f"{icon} {node}", expanded=False):
                    st.markdown(detail)
            else:
                st.markdown(
                    f"<div style='font-size:0.82rem;padding:2px 0'>"
                    f"{icon} <b>{node}</b> — {detail}</div>",
                    unsafe_allow_html=True,
                )
