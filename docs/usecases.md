# FHIR Mapping Agent — Use Cases & Positioning

> Living document. Captures the *why*, the *who*, the *how it's used*, and an honest
> answer to "doesn't this already exist?". Audience: future me, hiring managers,
> potential users, potential customers.

---

## 1. The pain we're solving

FHIR (Fast Healthcare Interoperability Resources) is the modern healthcare data
standard. The problem: almost no real system *speaks* FHIR natively. Every
hospital, lab, device, payer, and legacy EHR speaks its own dialect — custom
SQL tables, HL7v2 messages, ad-hoc CSV exports, proprietary JSON.

**Mapping that data into FHIR is an enormous, expensive, manual job.** Integration
engineers spend months per project doing it by hand:

1. Read source schema docs (often missing or wrong)
2. Eyeball sample records
3. Write a mapping spreadsheet (`PT_LAST_NM` → `Patient.name.family`)
4. Hand-write transform code
5. Run it, look at the validator output, fix the code
6. Repeat for every field, every resource type, every source system

This is the loop our agent automates.

---

## 2. Real-world use cases

### 2.1 Hospital migrating off a legacy EHR

A 300-bed hospital is moving from old Meditech/Cerner to a modern FHIR-native
platform (Epic, Azure Health Data Services, AWS HealthLake). They have **20
years of patient data** in custom tables and HL7v2 archives.

| | Without the agent | With the agent |
|---|---|---|
| Team | 4-6 integration engineers | 1-2 engineers + agent |
| Time | 6-18 months | 2-4 weeks |
| Cost | $500K-$2M | a fraction of that |

### 2.2 Lab/imaging vendor onboarding to a hospital network

A regional hospital network contracts a new outpatient lab. Lab sends results
in HL7v2 ORU^R01 messages; hospital data warehouse only accepts US Core
Observation. Today: 2-4 weeks per partner in Mirth/Rhapsody. With the agent:
hours.

### 2.3 Health insurance / claims aggregator

A health-tech startup ingests claims from 15 payers, each with their own JSON
or CSV format, and needs everything as FHIR Claim / ExplanationOfBenefit.
Schema changes from payers (which happen constantly) get re-mapped
automatically instead of breaking pipelines at 2am.

### 2.4 Medical device manufacturer

Connected ICU monitor emits proprietary JSON over MQTT. Every customer hospital
wants the data as FHIR Observation, conformant to *that hospital's* profile
(US Core, IPS, custom local). Today: a custom adapter per customer, blocking
sales for months. With the agent: per-customer mapping in days.

### 2.5 Multi-site clinical research

A 10-hospital cancer study needs unified data. Each site exports differently
— SQL dumps, CSVs, old C-CDA XML. Agent maps each site's data to a common
FHIR shape (e.g. mCODE for oncology). Without the agent, this is the project
that takes a postdoc 18 months and never finishes.

### 2.6 FHIR R4 → R5 (or R6) upgrade

FHIR is a living standard; many fields move between versions. Hospitals
upgrading have terabytes of R4 data needing re-mapping. Agent reads source
(R4) and target (R5) profiles, generates and validates the upgrade transform.
Repeatable across every healthcare org doing the same migration → strong
SaaS angle.

### 2.7 ONC / CMS interoperability compliance

US regulations (Cures Act, CMS interop rule, TEFCA) require providers to
expose patient data as US Core FHIR via APIs. Smaller clinics are years
behind because they can't afford the integration work. Agent + a low-cost
SaaS = compliance for a fraction of consulting fees.

---

## 3. How a user actually uses it

End-to-end UX for a non-technical-but-clinical user (e.g. integration analyst):

### Step 1 — Upload sample data
Drop in 5-50 representative source records via the web UI:
- HL7v2 messages (paste or `.hl7` file)
- CSV row(s)
- JSON sample
- (Future: SQL connection string + table name)

### Step 2 — Pick the target FHIR profile
Dropdown of common profiles — US Core Patient/Observation/Condition/etc.,
mCODE oncology, IPS — or paste a custom profile canonical URL.

### Step 3 — Click "Generate"
Agent runs the loop with **live progress visible** (this is where strong
observability matters):

```
[1/6]  analyze         ─ inferred 14 source fields
[2/6]  propose_mapping ─ 12 fields mapped (avg confidence 0.87)
[3/6]  generate_code   ─ 47 lines of Python emitted
[4/6]  run_sandbox     ─ ✓ executed safely, produced Patient resource
[5/6]  validate        ─ ✗ 2 errors, 1 warning vs us-core-patient
[6/6]  reflect         ─ "MRN identifier system URL is wrong; retry"
[1/6]  propose_mapping ─ iteration 2 …
…
✓ Conformant after 3 iterations (4.8s, $0.06)
```

### Step 4 — Review
Three-pane view:
- **Mapping table** — every source field → FHIR path; user can edit, override,
  or annotate any line
- **Generated transform code** — syntax-highlighted Python, read-only
- **Validation report** — errors/warnings with FHIRPath locations

User makes any human edits (the human-in-the-loop checkpoint required by
healthcare workflows) and clicks "Re-run" to see the impact.

### Step 5 — Export
Download the validated transform as one of:
- Standalone Python module (drop into Airflow/Dagster/Lambda)
- Mirth Connect channel XML
- Rhapsody mapping
- Azure Function / AWS Lambda handler
- Raw mapping spec JSON (for downstream tools)

### Step 6 — Run at scale
The exported artifact is just code. It runs anywhere — no dependency on the
agent service. The agent's job was to *write* the mapping; production runs
it without an LLM in the loop. **This is critical**: zero per-record LLM
cost in production, zero LLM latency, zero LLM-shaped failure modes.

---

## 4. Honest assessment

This section addresses real questions/doubts about the project.

### 4.1 Observation: "How effective this is depends on how strong the agents behave"

**Correct, and this is exactly what determines success.** Three things we're
doing to make this real, not a demo:

1. **Eval harness as a CI gate** (Phase 1.3). 50 fixture pairs of
   `(source data, expected FHIR resource)`. CI blocks merges if conformance
   regresses >5%. Without this, we'd have no idea if a prompt change made
   things better or worse — we'd be flying blind.
2. **Model router**: cheap models (`gpt-4o-mini`) for analysis and reflection
   where they're plenty smart; expensive models (`gpt-4o`) only for code
   generation where mistakes are costly. Keeps quality high, cost low.
3. **Critic / LLM-as-judge** as a second opinion on mappings. Catches
   "syntactically valid but semantically wrong" mappings (e.g. mapped
   `birth_date` to `Patient.deceasedDateTime` — passes the validator,
   destroys the patient).

### 4.2 Observation: "EHR systems save data in wildly different ways. Doing this 100% is gold. Logging/observability of agent nodes is also gold."

**Both are correct, and both are deliberate first-class features.**

- **Variability**: this is *why* the iterative reflect loop exists. The agent
  isn't expected to nail it on the first pass. It's expected to validate,
  read the validator's complaint ("Patient.identifier required"), notice the
  MRN field it ignored on pass 1, and self-correct. That loop is the whole
  reason we use LangGraph instead of a single LLM call.
- **Observability**: every node in the LangGraph emits a span to LangFuse
  (Phase 1.3). For each run we capture: which node ran, what input it
  received, what output/tool calls it produced, latency, token cost, errors.
  Reviewers can replay a run and see exactly *why* the agent did what it
  did. This is non-negotiable in healthcare — auditability is regulatory.
- **100%**? Honestly, no agent will ever hit 100% on the first try across
  every conceivable EHR. The realistic target is **80-90% of fields fully
  automated, the remaining 10-20% surfaced as low-confidence rows for the
  analyst to confirm**. That's still a 5-10x productivity gain over today.

### 4.3 Doubt: "This is only a mapping project. No saving or further use considered."

**Correct, and that's intentional scope, not an oversight.** Here's why:

The agent's *output* is a **reusable transform artifact** (Python module,
mapping spec, channel XML). That artifact lives forever and runs in whatever
production system the customer already uses — Mirth, Rhapsody, Iguana,
Airflow, Lambda, plain `cron`. We don't try to be the runtime.

Why this is the right scope:

- **Avoids the "platform trap"**: building yet another integration engine
  competes with mature, deeply-entrenched products. Generating mappings
  *for* those engines is a clean wedge.
- **Lower regulatory burden**: we never touch production PHI in production.
  We see only the samples needed to design the mapping, then we're out.
- **Easier sales**: customers don't have to rip out their existing
  infrastructure. The agent slots in beside it.

If we ever want to extend, the natural follow-ons are:
- a thin **runtime adapter** that streams new records through a generated
  transform with monitoring (separate product)
- a **drift detector** that re-runs the agent when source schemas change
  (separate product)
- but those are *after* the core mapping value is proven.

### 4.4 Doubt: "Mirth Connect, Rhapsody, Iguana already do this. What's special about ours?"

**Important question. Honest answer: those are not our competitors — they're
our customers' runtime, and we generate the mappings *for* them.**

Mirth/Rhapsody/Iguana/InterSystems Ensemble are **integration engines**.
They are the trucks. They run channels, queue messages, retry, monitor,
deliver. They are excellent at what they do.

But — **none of them write the mapping for you**. A Mirth channel that
maps an HL7v2 ADT to a FHIR Patient is still hand-written by an engineer
in JavaScript or visual mapping tools. Mirth doesn't read your source data,
infer a schema, propose mappings, generate code, or validate against US Core.
That work — the *design-time* work — is exactly the gap we fill.

| | Mirth/Rhapsody/Iguana | This agent |
|---|---|---|
| Job | **Run** integration channels in production | **Author** the mappings those channels run |
| Input | A finished mapping someone wrote | Raw source samples + a target profile |
| Output | Transformed messages, queues, audit logs | A validated transform artifact |
| Who uses it | Ops engineers, 24/7 | Integration analysts, design-time |
| LLM in loop | No | Yes (only at design-time, never in prod) |

So the pitch is: *"Use our agent to generate your Mirth channels in days
instead of months. Then run them in Mirth like you always have."*

What is genuinely different and defensible:

1. **LLM-driven mapping authoring**. None of the legacy engines have this.
   Newer entrants (Redox, Particle Health, Health Gorilla) provide
   pre-built mappings to specific endpoints — but they don't help you map
   *your* unique source data.
2. **Self-correcting loop with FHIR validator feedback**. A code-gen LLM
   alone can't do this. An agent can.
3. **Profile-aware**. Most tools target generic FHIR R4. We target the
   specific profile (US Core, mCODE, IPS, custom) and validate against it.
4. **Domain depth**. The author has 17 years of FHIR + radiology
   experience. That shows up in prompts, eval fixtures, and what edge
   cases we test for. Generic LLM tooling teams don't have this context.

### 4.5 Are we one in a crowd?

There is no crowd yet — there is **one or two early commercial efforts**
(some startup demos in 2025-2026, mostly pitching Series A) plus a lot of
legacy integration engines that don't do this. The window to plant a flag
in OSS healthcare AI agents is open *right now*. That's the bet.

The defensible moats are not "we have a clever LangGraph": those are
table stakes. The moats are:

- **The eval suite** (50+ realistic source-to-FHIR pairs with labels) —
  hard to build without domain knowledge, valuable forever
- **The prompt corpus** tuned for FHIR vocabulary, profiles, terminology
- **OSS distribution** — being the default tool in healthcare-AI tutorials
  and `awesome-fhir` lists matters a lot
- **The author's credibility** in the FHIR community

---

### 2.8 Custom fields with no profile mapping (the "extra column" problem)

Real EHRs almost always carry fields that don't exist in US Core or any
standard IG: `MyChart_PreferredContactTime`, `SpecimenCourierID`,
`PriorStudyAccessionNumber`, `GestationalAgeAtBirth_Weeks`. The client
still needs them — losing data is unacceptable.

FHIR's official answer is **extensions**. Every resource can carry an
`extension[]` array with arbitrary structured data. Three strategies the
agent should support (planned for Phase 1.4+):

| Strategy | When to use | Output |
|---|---|---|
| **Drop with warning** | Field is administrative junk (DB row IDs, source timestamps) | Skip mapping, record in `unmapped_fields` so a human reviewer sees it |
| **Map to known IG extension** | Field is medically meaningful and a published extension exists (HL7, US Core, UK Core, etc.) | Use the published canonical URL |
| **Generate custom extension** | No standard exists, client wants it preserved | Mint a URL under client's namespace, e.g. `http://hospital-x.org/fhir/StructureDefinition/preferred-contact-time` |

HAPI validation accepts extensions even against US Core — they're allowed
unless a profile explicitly forbids them (almost never).

**Today's status (Phase 1.2):** the codegen LLM *can* emit extensions
(nothing stops it), but we have no explicit model field for unmapped
sources, no extension registry lookup, and no eval coverage for this case.
Phase 1.3 fixtures will include at least one unmappable-field case so we
start measuring this immediately.

---

## 5. What this project is *not* (scope guardrails)

To stay honest and avoid scope creep:

- **Not a runtime engine** — we don't replace Mirth/Rhapsody
- **Not a FHIR server** — we don't store resources (use HAPI, Medplum, etc.)
- **Not a terminology service** — we *call* tx.fhir.org, we don't host it
- **Not for real PHI** — synthetic and public test data only in this repo
- **Not multimodal** — text/structured data only, not DICOM imaging or
  scanned documents
- **Not on-prem** — cloud SaaS / containerized only

These boundaries are deliberate. They keep the project shippable, focused,
and easy to explain.

---

## 6. North-star metric

If this project succeeds, the single metric that matters is:

> **Wall-clock time from "here are sample records and a target profile"
> to "here is a validated FHIR transform that passes US Core conformance
> on a holdout set."**

Today (manual): **days to weeks per resource type.**
Target with agent: **single-digit minutes per resource type.**

Everything else — cost per run, latency per node, eval scores — is in
service of that one number.
