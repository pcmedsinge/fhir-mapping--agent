"""FHIR Mapping Agent — live demo.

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

# ── Pipeline definition — matches LangGraph node order ───────────────────────
# (key, icon, label, description)
PIPELINE = [
    ("analyze",         "🔍", "Analyse source",   "Detect format, extract all fields"),
    ("propose_mapping", "📐", "Propose mapping",  "Design FHIR field mappings"),
    ("generate_code",   "💻", "Generate code",    "Write Python transformation"),
    ("run_sandbox",     "▶",  "Run in sandbox",   "Execute transformation safely"),
    ("validate",        "✅", "Validate FHIR",    "Check profile conformance"),
    ("reflect",         "🔄", "Reflect & refine", "Review output, retry if needed"),
]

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

# ── Page config ───────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="FHIR Mapping Agent",
    page_icon="🏥",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
      /* ── Outer container — give title room to breathe ── */
      .block-container {
        padding-top: 2rem !important;
        padding-bottom: 0.5rem !important;
        overflow: visible !important;
      }
      /* ── Title div (not h1 — avoids Streamlit h1 CSS override) ── */
      .app-title {
        font-size: 1.75rem;
        font-weight: 700;
        line-height: 1.2;
        margin: 0 0 0.5rem 0;
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 0.5rem 0.8rem;
      }
      .app-title .sub  { font-size: 0.82rem; color: #888; font-weight: 400; }
      .app-title .badge {
        margin-left: auto;
        font-size: 0.82rem;
        background: #1a4a1a;
        color: #5dbb5d;
        border: 1px solid #2d7a2d;
        border-radius: 6px;
        padding: 3px 12px;
        font-weight: 500;
        white-space: nowrap;
      }
      /* ── Example picker label ── */
      .picker-label {
        font-size: 0.8rem;
        color: #999;
        margin-bottom: 4px;
      }
      /* ── Select box ── */
      [data-baseweb="select"] span { font-size: 1.05rem !important; }
      div[data-baseweb="select"] > div { min-height: 42px !important; align-items: center !important; }
      /* ── Panels ── */
      h3 { font-size: 1.0rem !important; margin: 0 0 0.4rem 0 !important; }
      .stAlert { padding: 0.4rem 0.8rem !important; font-size: 0.88rem !important; }
      .stJson  { font-size: 0.82rem !important; }
      /* ── Pipeline step rows ── */
      .ps {
        display: flex;
        align-items: flex-start;
        gap: 8px;
        padding: 6px 6px 6px 10px;
        border-left: 3px solid transparent;
        margin: 3px 0;
        font-size: 0.88rem;
        line-height: 1.4;
        border-radius: 0 4px 4px 0;
      }
      .ps.done    { border-left-color: #2d7a2d; }
      .ps.running { border-left-color: #4a9eff; background: rgba(74,158,255,0.07); font-weight: 600; }
      .ps.waiting { border-left-color: #2a2a2a; opacity: 0.38; }
      .ps-detail  { font-size: 0.77rem; color: #888; margin-top: 1px; }
      .ps.done  .ps-detail { color: #5dbb5d; }
      /* ── Pulse animation for active step icon ── */
      @keyframes pulse-icon {
        0%   { opacity: 1;   transform: scale(1.0); }
        50%  { opacity: 0.4; transform: scale(0.85); }
        100% { opacity: 1;   transform: scale(1.0); }
      }
      .pulse { display:inline-block; animation: pulse-icon 1.3s ease-in-out infinite; }
      /* ── Elapsed timer ── */
      .elapsed {
        float: right;
        font-size: 0.75rem;
        color: #4a9eff;
        font-variant-numeric: tabular-nums;
        font-weight: 400;
      }
    </style>
    """,
    unsafe_allow_html=True,
)

# ── Sidebar ───────────────────────────────────────────────────────────────────

with st.sidebar:
    st.markdown("### 🏥 FHIR Mapping Agent")
    st.caption("Autonomous LLM agent — any healthcare format → FHIR R4")
    st.markdown(
        "**Pipeline:** Analyse → Propose → Generate code → "
        "Execute in sandbox → Validate → Reflect & retry\n\n"
        "**Formats:** CSV, JSON, HL7v2\n\n"
        "**Powered by:** GPT-4o-mini · LangGraph · FastAPI"
    )

# ── Health check ──────────────────────────────────────────────────────────────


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

# ── Title — plain <div>, never clipped by Streamlit h1 CSS ───────────────────

st.markdown(
    "<div class='app-title'>"
    "🏥 FHIR Mapping Agent"
    "<span class='sub'>— Live Demo</span>"
    "<span class='badge'>🟢 API online</span>"
    "</div>",
    unsafe_allow_html=True,
)

# ── Example picker — labelled so users know what it does ─────────────────────

st.markdown(
    "<div class='picker-label'>"
    "↓ &nbsp;Pick a sample healthcare dataset — the agent will map it to FHIR R4 in real time"
    "</div>",
    unsafe_allow_html=True,
)

pick_col, btn_col = st.columns([7, 2])
with pick_col:
    example_name = st.selectbox(
        "Example",
        options=list(EXAMPLES.keys()),
        label_visibility="collapsed",
    )
with btn_col:
    run_btn = st.button("▶ Run", type="primary", use_container_width=True)

example = EXAMPLES[example_name]
st.caption(
    f"💡 **{example['source_format'].upper()}** &nbsp;·&nbsp; "
    f"{example['target_profile'].split('/')[-1]} &nbsp;·&nbsp; "
    f"{example['hint']}",
)

# ── Three bordered panels ─────────────────────────────────────────────────────

src_col, out_col, trace_col = st.columns(3)
payload_val = example["payload"]

with src_col:
    with st.container(border=True):
        st.markdown("### 📄 Source data")
        if isinstance(payload_val, str):
            raw_display = payload_val.replace("\r", "\n")
            source_text = st.text_area(
                "hl7", value=raw_display, height=480, label_visibility="collapsed"
            )
            payload_to_send = source_text.replace("\n", "\r")
        else:
            source_json = st.text_area(
                "json",
                value=json.dumps(payload_val, indent=2),
                height=480,
                label_visibility="collapsed",
            )
            try:
                payload_to_send = json.loads(source_json)
            except json.JSONDecodeError:
                st.error("Invalid JSON")
                payload_to_send = None

out_placeholder   = out_col.empty()
trace_placeholder = trace_col.empty()

# ── Render helpers ────────────────────────────────────────────────────────────


def _render_out_idle() -> None:
    with out_placeholder.container():
        with st.container(border=True):
            st.markdown("### 🏥 FHIR output")
            st.caption("Click ▶ Run to map this data")


def _render_out_running() -> None:
    with out_placeholder.container():
        with st.container(border=True):
            st.markdown("### 🏥 FHIR output")
            st.info("Agent is mapping — FHIR resource appears here when done", icon="⏳")


def _render_out_result(result: dict, error: str | None) -> None:
    fhir_resource = result.get("transformed_resource")
    is_conformant = result.get("is_conformant", False)
    iterations    = result.get("iterations", "?")
    rtype         = result.get("target_resource_type", "?")
    badge         = "🟡 validator offline" if not is_conformant else "✅ conformant"
    with out_placeholder.container():
        with st.container(border=True):
            st.markdown("### 🏥 FHIR output")
            st.caption(f"{rtype} · {badge} · {iterations} iteration(s)")
            if fhir_resource:
                st.json(fhir_resource, expanded=2)
            elif error:
                st.error(f"Agent failed: {error}")
            else:
                st.warning("No resource produced.")


def _build_pipeline_html(history: list[str], running: bool, elapsed: int) -> str:
    """Build the pipeline roadmap as HTML — shown live while agent runs."""

    # Work out which pipeline keys are done + what detail they produced
    completed: dict[str, str] = {}  # key → result detail string
    for step in history:
        parts  = step.split(":", 1)
        node   = parts[0].strip()
        detail = parts[1].strip() if len(parts) > 1 else ""
        for key, *_ in PIPELINE:
            if node.startswith(key) and key not in completed:
                completed[key] = detail

    # First incomplete step = currently running
    current_key = None
    if running:
        for key, *_ in PIPELINE:
            if key not in completed:
                current_key = key
                break

    elapsed_html = (
        f"<span class='elapsed'>⏱ {elapsed}s</span>" if (running and elapsed) else
        (f"<span class='elapsed' style='color:#5dbb5d'>✓ {elapsed}s</span>" if elapsed else "")
    )
    html = f"<div style='font-size:1.0rem;font-weight:700;margin:0 0 0.6rem 0'>🤖 Agent steps {elapsed_html}</div>"

    if not history and not running:
        html += (
            "<div style='color:#555;font-size:0.85rem;padding:8px 0'>"
            "Reasoning trace will appear here — click ▶ Run to start"
            "</div>"
        )
        return html

    rows = []
    for key, icon, label, desc in PIPELINE:
        if key in completed:
            d = completed[key] or desc
            if len(d) > 90:
                d = d[:87] + "…"
            rows.append(
                f"<div class='ps done'>"
                f"<span>🟢</span>"
                f"<div><div><b>{label}</b></div>"
                f"<div class='ps-detail'>{d}</div>"
                f"</div></div>"
            )
        elif key == current_key:
            rows.append(
                f"<div class='ps running'>"
                f"<span class='pulse'>⚙️</span>"
                f"<div><div><b>{label}</b></div>"
                f"<div class='ps-detail'>{desc}…</div>"
                f"</div></div>"
            )
        else:
            rows.append(
                f"<div class='ps waiting'>"
                f"<span>{icon}</span>"
                f"<div><div><b>{label}</b></div>"
                f"<div class='ps-detail'>{desc}</div>"
                f"</div></div>"
            )

    html += "\n".join(rows)
    return html


def _render_trace(history: list[str], running: bool = False, elapsed: int = 0) -> None:
    html = _build_pipeline_html(history, running, elapsed)
    with trace_placeholder.container():
        with st.container(border=True):
            st.markdown(html, unsafe_allow_html=True)


# ── API helpers ───────────────────────────────────────────────────────────────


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


# ── Initial idle render ───────────────────────────────────────────────────────

_render_out_idle()
_render_trace([], running=False)

# ── Run — live pipeline updates ───────────────────────────────────────────────

if run_btn and payload_to_send is not None:

    try:
        job_id = _submit_job(
            example["source_format"], payload_to_send, example["target_profile"]
        )
    except Exception as exc:
        st.error(f"Failed to submit job: {exc}")
        st.stop()

    start_time = time.time()
    _render_out_running()
    _render_trace([], running=True, elapsed=0)

    result_data: dict | None = None
    deadline = start_time + 120

    while time.time() < deadline:
        elapsed = int(time.time() - start_time)
        try:
            resp = requests.get(f"{API_BASE}/jobs/{job_id}", timeout=5)
            data = resp.json()
        except Exception:
            _render_trace([], running=True, elapsed=elapsed)
            time.sleep(2)
            continue

        partial_history: list[str] = (data.get("result") or {}).get("history", [])
        is_done = data["status"] in ("completed", "failed")

        _render_trace(partial_history, running=not is_done, elapsed=elapsed)

        if is_done:
            result_data = data
            break

        time.sleep(2)

    if result_data is None:
        st.error("Timed out waiting for agent (120 s)")
        st.stop()

    final_result  = result_data.get("result") or {}
    final_error   = result_data.get("error") or final_result.get("error")
    final_history = final_result.get("history", [])
    final_elapsed = int(time.time() - start_time)

    _render_out_result(final_result, final_error)
    _render_trace(final_history, running=False, elapsed=final_elapsed)
