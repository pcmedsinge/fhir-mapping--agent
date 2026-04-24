# Fixtures

Synthetic source data and expected FHIR outputs used for testing and eval.

## Layout (to be populated in Phase 1.1 step 4)

```
fixtures/
├── sources/            # Source-side samples
│   ├── hl7v2/          # ADT^A01, ORU^R01, etc.
│   ├── csv/            # Patient/observation CSV variants
│   └── json/           # Custom EHR JSON shapes
├── profiles/           # Target FHIR profile metadata (canonical URLs)
└── eval/               # Paired source -> expected-FHIR examples
    └── <case_id>/
        ├── source.<ext>
        ├── target_profile.txt
        └── expected.json
```

## Generation

Synthea-generated patients (R4) are NOT committed; a script under `scripts/gen_synthea.py` will produce them on demand and emit derived source-format variants.

## Privacy

Only synthetic data — no PHI under any circumstances.
