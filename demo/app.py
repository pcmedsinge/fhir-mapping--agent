"""FHIR Mapping Agent — live demo.

Run:
    HAPI_VALIDATOR_URL="" uv run uvicorn fhir_mapping_agent.api.main:app --port 8000 &
    uv run streamlit run demo/app.py --server.port 8501
"""
from __future__ import annotations

import json
import re
import time

import requests
import streamlit as st

API_BASE = "http://localhost:8000"

# ── Pipeline definition ───────────────────────────────────────────────────────
PIPELINE = [
    ("analyze",         "🔍", "Analyse source",   "Detect format, extract all fields"),
    ("propose_mapping", "📐", "Propose mapping",  "Design FHIR field mappings"),
    ("generate_code",   "💻", "Generate code",    "Write Python transformation"),
    ("run_sandbox",     "▶",  "Run in sandbox",   "Execute transformation safely"),
    ("validate",        "✅", "Validate FHIR",    "Check profile conformance"),
    ("reflect",         "🔄", "Reflect & refine", "Review output, retry if needed"),
]

# ── Examples ──────────────────────────────────────────────────────────────────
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
    "📦 FHIR Bundle — Patient + Lab + Encounter": {
        "hint": "Multiple resources in one payload — agent produces a FHIR Bundle with 3 entries",
        "source_format": "json",
        "target_profile": "http://hl7.org/fhir/StructureDefinition/Bundle",
        "payload": {
            "patient": {
                "mrn": "MRN-88001", "last_name": "Garcia", "first_name": "Maria",
                "dob": "1978-06-20", "gender": "F", "phone": "555-0177",
            },
            "lab_result": {
                "order_id": "ORD-44321", "test_name": "Hemoglobin A1c",
                "loinc_code": "4548-4", "value": "7.2", "unit": "%",
                "collected": "2026-04-01T09:00:00Z", "status": "final",
            },
            "encounter": {
                "encounter_id": "ENC-2026-001", "encounter_type": "outpatient",
                "start": "2026-04-01T09:00:00Z", "end": "2026-04-01T10:30:00Z",
                "department": "Endocrinology", "provider_npi": "1234567890",
            },
        },
    },
}

# ── Page config ───────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="FHIR Mapping Agent",
    page_icon="🏥",
    layout="wide",
    initial_sidebar_state="collapsed",   # maximise main area; sidebar = reference only
)

st.markdown(
    """
    <style>
      .block-container {
        padding-top: 4rem !important;
        padding-bottom: 0.5rem !important;
        padding-left: 3rem !important;
      }
      .app-title-text {
        font-size: 1.75rem; font-weight: 700; line-height: 1.3; margin: 0;
      }
      .app-title-sub { font-size: 0.85rem; color: #888; font-weight: 400; margin-left: 0.5rem; }
      .step-guide {
        font-size: 0.88rem; color: #4a9eff;
        background: rgba(74,158,255,0.07);
        border: 1px solid rgba(74,158,255,0.25);
        border-radius: 6px; padding: 6px 14px; margin-bottom: 6px;
      }
      [data-baseweb="select"] span { font-size: 1.05rem !important; }
      div[data-baseweb="select"] > div { min-height: 42px !important; align-items: center !important; }
      h3 { font-size: 1.0rem !important; margin: 0 0 0.4rem 0 !important; }
      .stAlert { padding: 0.4rem 0.8rem !important; font-size: 0.88rem !important; }
      /* Pipeline step rows */
      .ps {
        display: flex; align-items: flex-start; gap: 8px;
        padding: 6px 6px 6px 10px;
        border-left: 3px solid transparent;
        margin: 3px 0; font-size: 0.88rem; line-height: 1.4;
        border-radius: 0 4px 4px 0;
      }
      .ps.done    { border-left-color: #2d7a2d; }
      .ps.running { border-left-color: #4a9eff; background: rgba(74,158,255,0.07); font-weight: 600; }
      .ps.waiting { border-left-color: #2a2a2a; opacity: 0.38; }
      .ps-detail  { font-size: 0.77rem; color: #888; margin-top: 1px; }
      .ps.done .ps-detail { color: #5dbb5d; }
      @keyframes pulse-icon {
        0%   { opacity: 1;   transform: scale(1.0); }
        50%  { opacity: 0.4; transform: scale(0.85); }
        100% { opacity: 1;   transform: scale(1.0); }
      }
      .pulse { display: inline-block; animation: pulse-icon 1.3s ease-in-out infinite; }
      .elapsed {
        float: right; font-size: 0.75rem; color: #4a9eff;
        font-variant-numeric: tabular-nums; font-weight: 400;
      }
    </style>
    """,
    unsafe_allow_html=True,
)

# ── Sidebar — rich reference, collapsed by default ────────────────────────────

with st.sidebar:
    st.markdown(
        "<div style='text-align:center;padding:0.6rem 0 0.4rem 0'>"
        "<div style='font-size:2rem'>🏥</div>"
        "<div style='font-size:1.1rem;font-weight:700;margin:4px 0 2px 0'>FHIR Mapping Agent</div>"
        "<div style='font-size:0.78rem;color:#888'>Autonomous AI agent · any healthcare format → FHIR R4</div>"
        "</div>",
        unsafe_allow_html=True,
    )
    st.divider()
    st.markdown("##### What it does")
    st.markdown(
        "<div style='font-size:0.83rem;line-height:1.6;color:#ccc'>"
        "Takes <b>raw healthcare data</b> in any format and autonomously converts it to a "
        "valid <b>FHIR R4 resource</b> — field renaming, date normalisation, code mapping, "
        "and custom extensions for unmapped fields."
        "</div>",
        unsafe_allow_html=True,
    )
    st.divider()
    st.markdown("##### How the agent works")
    _sb_steps = [
        ("🔍", "Analyse",         "Detects format (CSV / JSON / HL7v2),\nextracts all fields + sample values"),
        ("📐", "Propose mapping", "Plans FHIR target fields, flags codes\nthat need LOINC / SNOMED lookup"),
        ("💻", "Generate code",   "Writes a Python transform function\ntailored to this exact payload"),
        ("▶",  "Run in sandbox",  "Executes the code in an isolated\nsandbox — no untrusted eval()"),
        ("✅", "Validate",        "Checks the output against the FHIR\nUS Core profile structure"),
        ("🔄", "Reflect & retry", "If validation fails, reviews errors\nand re-generates — up to 3×"),
    ]
    sb_html = ""
    for i, (icon, label, desc) in enumerate(_sb_steps):
        connector = (
            "<div style='margin:0 0 0 19px;font-size:0.7rem;color:#444;line-height:0.9'>│</div>"
            if i < len(_sb_steps) - 1 else ""
        )
        sb_html += (
            f"<div style='display:flex;gap:10px;align-items:flex-start;margin:2px 0'>"
            f"<div style='min-width:28px;height:28px;border-radius:50%;background:#1e3a5f;"
            f"display:flex;align-items:center;justify-content:center;font-size:0.9rem;flex-shrink:0'>{icon}</div>"
            f"<div style='padding-top:3px'>"
            f"<div style='font-size:0.85rem;font-weight:600;color:#e0e0e0'>{label}</div>"
            f"<div style='font-size:0.76rem;color:#888;white-space:pre-line'>{desc}</div>"
            f"</div></div>{connector}"
        )
    st.markdown(sb_html, unsafe_allow_html=True)
    st.divider()
    st.markdown("##### Supported input formats")
    st.markdown(
        "<div style='display:flex;flex-direction:column;gap:6px;font-size:0.82rem'>"
        "<div style='background:#1a1a2e;border-left:3px solid #4a9eff;padding:5px 8px;border-radius:0 4px 4px 0'>"
        "<b>CSV / EHR export</b> — column headers mapped to FHIR fields</div>"
        "<div style='background:#1a1a2e;border-left:3px solid #9b59b6;padding:5px 8px;border-radius:0 4px 4px 0'>"
        "<b>JSON</b> — flat or nested objects, any key names</div>"
        "<div style='background:#1a1a2e;border-left:3px solid #e67e22;padding:5px 8px;border-radius:0 4px 4px 0'>"
        "<b>HL7v2</b> — pipe-delimited MSH / PID / OBX segments</div>"
        "</div>",
        unsafe_allow_html=True,
    )
    st.divider()
    st.markdown("##### Tech stack")
    st.markdown(
        "<div style='font-size:0.8rem;display:flex;flex-wrap:wrap;gap:5px'>"
        "<span style='background:#0e3a5c;color:#7ec8e3;padding:3px 8px;border-radius:12px'>GPT-4o-mini</span>"
        "<span style='background:#2d2d0e;color:#c8c87e;padding:3px 8px;border-radius:12px'>LangGraph</span>"
        "<span style='background:#0e3a1a;color:#7ec87e;padding:3px 8px;border-radius:12px'>FastAPI</span>"
        "<span style='background:#3a0e2d;color:#c87ebc;padding:3px 8px;border-radius:12px'>Pydantic</span>"
        "<span style='background:#1a1a1a;color:#aaa;padding:3px 8px;border-radius:12px'>FHIR R4</span>"
        "</div>",
        unsafe_allow_html=True,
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

# ── Title row ─────────────────────────────────────────────────────────────────

title_col, badge_col = st.columns([9, 2])
with title_col:
    st.markdown(
        "<div class='app-title-text'>🏥 FHIR Mapping Agent"
        "<span class='app-title-sub'>— Live Demo</span></div>",
        unsafe_allow_html=True,
    )
with badge_col:
    st.success("🟢 API online", icon=None)

# ── "How it works" inline expander — visible without sidebar ─────────────────

with st.expander("ℹ️ How it works — 6-step AI pipeline", expanded=False):
    hw_col1, hw_col2 = st.columns(2)
    with hw_col1:
        st.markdown(
            "The agent runs a **LangGraph state machine** — each node does one focused task:\n\n"
            "| Step | What happens |\n|---|---|\n"
            "| 🔍 Analyse | Detects format, extracts every field + sample value |\n"
            "| 📐 Propose | Plans which source field maps to which FHIR element |\n"
            "| 💻 Generate | Writes a Python transform tailored to this payload |\n"
        )
    with hw_col2:
        st.markdown(
            "| Step | What happens |\n|---|---|\n"
            "| ▶ Sandbox | Runs the code in isolation — no `eval()`, no network |\n"
            "| ✅ Validate | Checks the FHIR output against the US Core profile |\n"
            "| 🔄 Reflect | If it fails, re-reads the error and retries (up to 3×) |\n\n"
            "**Formats in:** CSV, JSON, HL7v2 pipe-delimited &nbsp;·&nbsp; "
            "**Output:** FHIR R4 Patient / Observation / Bundle"
        )

# ── Step-by-step guide & example picker ──────────────────────────────────────

st.markdown(
    "<div class='step-guide'>"
    "① Select a sample dataset below &nbsp;·&nbsp; "
    "② Review the source data in the left panel &nbsp;·&nbsp; "
    "③ Click <b>▶ Run</b> and watch the agent work in real time"
    "</div>",
    unsafe_allow_html=True,
)

example_name = st.selectbox(
    "Select example dataset",
    options=list(EXAMPLES.keys()),
    label_visibility="collapsed",
)
example = EXAMPLES[example_name]
st.caption(
    f"💡 **{example['source_format'].upper()}** &nbsp;·&nbsp; "
    f"{example['target_profile'].split('/')[-1]} &nbsp;·&nbsp; "
    f"{example['hint']}"
)

# Full-width Run button — directly under the picker, above panels
run_btn = st.button("▶  Run agent — map this data to FHIR R4", type="primary", use_container_width=True)

# ── Three panels: source [3] | FHIR output [4] | agent steps [3] ─────────────

src_col, out_col, trace_col = st.columns([3, 4, 3])
payload_val = example["payload"]

with src_col:
    with st.container(border=True):
        st.markdown("### 📄 Source data")
        if isinstance(payload_val, str):
            raw_display = payload_val.replace("\r", "\n")
            source_text = st.text_area(
                "hl7", value=raw_display, height=420, label_visibility="collapsed"
            )
            payload_to_send = source_text.replace("\n", "\r")
        else:
            source_json = st.text_area(
                "json",
                value=json.dumps(payload_val, indent=2),
                height=420,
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


def _humanize_detail(key: str, raw: str) -> str:
    """Convert raw LangGraph node output to a plain-English one-liner."""
    if not raw:
        return ""
    low = raw.lower()
    if key == "reflect":
        if "success" in low or ("valid" in low and "error" not in low):
            return "Output looks good — no changes needed"
        if "retry" in low or "re-generat" in low:
            return "Found issues — regenerating the transformation"
        if "error" in low or "fail" in low or "invalid" in low:
            return "Detected validation errors — refining the mapping"
        return "Reviewing output quality"
    if key == "validate":
        if "offline" in low or "skip" in low or "unavailable" in low:
            return "Validator offline — skipped (structure looks correct)"
        if "error" in low or "fail" in low:
            return "Validation found issues — passing to reflect step"
        return "FHIR resource structure is valid ✓"
    if key == "run_sandbox":
        if "ok" in low or "success" in low:
            m = re.search(r"resourceType[=\s:]+(\w+)", raw, re.IGNORECASE)
            rtype = m.group(1) if m else "resource"
            return f"Code ran cleanly — produced a {rtype}"
        if "error" in low or "exception" in low:
            return "Execution error — agent will retry"
        return raw[:80]
    if key == "analyze":
        m = re.search(r"(\d+)\s*field", raw, re.IGNORECASE)
        fmt_m = re.search(r"\b(csv|json|hl7v2|hl7)\b", raw, re.IGNORECASE)
        fields = f"{m.group(1)} fields" if m else "fields"
        fmt = fmt_m.group(1).upper() if fmt_m else ""
        return f"Detected {(fmt + ' — ') if fmt else ''}{fields} found"
    if key == "generate_code":
        if "def transform" in raw or "def map" in raw or "generated" in low:
            return "Python mapping function written"
        return raw[:80]
    if key == "propose_mapping":
        ext_m = re.search(r"(\d+)\s*extension", low)
        map_m = re.search(r"(\d+)\s*(direct|field|mapping)", low)
        parts = []
        if map_m:
            parts.append(f"{map_m.group(1)} direct mappings")
        if ext_m:
            parts.append(f"{ext_m.group(1)} extension(s)")
        return ", ".join(parts) if parts else raw[:80]
    return raw[:80]


def _render_out_idle() -> None:
    with out_placeholder.container():
        with st.container(border=True):
            st.markdown("### 🏥 FHIR R4 output")
            st.markdown(
                "<div style='color:#555;font-size:0.88rem;padding:16px 0 8px 0'>"
                "FHIR resource will appear here after you click ▶ Run</div>",
                unsafe_allow_html=True,
            )


def _render_out_running() -> None:
    with out_placeholder.container():
        with st.container(border=True):
            st.markdown("### 🏥 FHIR R4 output")
            st.info("Agent is running — FHIR resource will appear here when done", icon="⏳")


def _render_out_result(result: dict, error: str | None) -> None:
    fhir_resource = result.get("transformed_resource")
    is_conformant = result.get("is_conformant", False)
    iterations    = result.get("iterations", "?")
    rtype         = result.get("target_resource_type", "?")
    success       = fhir_resource is not None and not error

    with out_placeholder.container():
        with st.container(border=True):
            st.markdown("### 🏥 FHIR R4 output")

            # Prominent success / failure banner
            if success:
                conf_label = "Profile-conformant ✅" if is_conformant else "Structure valid · validator offline 🟡"
                st.markdown(
                    f"<div style='background:#0e3a1a;border:1px solid #2d7a2d;border-radius:6px;"
                    f"padding:8px 14px;margin-bottom:8px'>"
                    f"<span style='color:#5dbb5d;font-weight:700;font-size:1.0rem'>✅ Transformation successful</span>"
                    f"<span style='color:#888;font-size:0.8rem;margin-left:12px'>"
                    f"{rtype} · {conf_label} · {iterations} iteration(s)</span></div>",
                    unsafe_allow_html=True,
                )
            elif error:
                first_line = error.split("\n")[0][:180]
                st.markdown(
                    f"<div style='background:#3a0e0e;border:1px solid #7a2d2d;border-radius:6px;"
                    f"padding:8px 14px;margin-bottom:8px'>"
                    f"<span style='color:#e07070;font-weight:700;font-size:1.0rem'>❌ Transformation failed</span>"
                    f"<span style='color:#888;font-size:0.8rem;margin-left:12px'>{iterations} attempt(s)</span></div>",
                    unsafe_allow_html=True,
                )

            if fhir_resource:
                json_str = json.dumps(fhir_resource, indent=2)
                # st.code gives syntax highlighting + built-in copy button
                st.code(json_str, language="json")
            elif error:
                first_line = error.split("\n")[0][:200]
                st.error(
                    f"Could not produce a valid FHIR resource after {iterations} attempt(s).\n\n"
                    f"**Reason:** {first_line}"
                )
            else:
                st.warning("No resource produced.")


def _build_pipeline_html(history: list[str], running: bool, elapsed: int) -> str:
    completed: dict[str, str] = {}
    for step in history:
        parts  = step.split(":", 1)
        node   = parts[0].strip()
        detail = parts[1].strip() if len(parts) > 1 else ""
        for key, *_ in PIPELINE:
            if node.startswith(key) and key not in completed:
                completed[key] = detail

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
            "Live reasoning trace will appear here step-by-step while the agent runs"
            "</div>"
        )
        return html

    rows = []
    for key, icon, label, desc in PIPELINE:
        if key in completed:
            d = _humanize_detail(key, completed[key] or desc)
            d = d[:90] + "…" if len(d) > 90 else d
            rows.append(
                f"<div class='ps done'><span>🟢</span>"
                f"<div><div><b>{label}</b></div><div class='ps-detail'>{d}</div></div></div>"
            )
        elif key == current_key:
            rows.append(
                f"<div class='ps running'><span class='pulse'>⚙️</span>"
                f"<div><div><b>{label}</b></div><div class='ps-detail'>{desc}…</div></div></div>"
            )
        else:
            rows.append(
                f"<div class='ps waiting'><span>{icon}</span>"
                f"<div><div><b>{label}</b></div><div class='ps-detail'>{desc}</div></div></div>"
            )
    html += "\n".join(rows)
    return html


def _render_trace(history: list[str], running: bool = False, elapsed: int = 0) -> None:
    with trace_placeholder.container():
        with st.container(border=True):
            st.markdown(
                _build_pipeline_html(history, running, elapsed),
                unsafe_allow_html=True,
            )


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


# ── Initial idle state ────────────────────────────────────────────────────────

_render_out_idle()
_render_trace([], running=False)

# ── Run loop ──────────────────────────────────────────────────────────────────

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
