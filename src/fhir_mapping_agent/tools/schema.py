"""Schema introspection tool — infers SourceSchema from raw payloads."""

from __future__ import annotations

import csv
import io
import json

from fhir_mapping_agent.models import SourceFormat, SourceSchema


def introspect(format: SourceFormat, raw: str, name: str = "unknown") -> SourceSchema:
    """Infer a SourceSchema from a sample payload.

    Parses JSON objects and CSV rows to extract field names and sample values.
    Falls back to an empty schema on any parse error.
    """
    fields: dict[str, str] = {}
    try:
        if format in (SourceFormat.JSON, SourceFormat.CSV):
            # CSV rows are often sent as JSON-encoded dicts by the API caller.
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                fields = {k: str(v)[:100] for k, v in parsed.items()}
        if not fields and format == SourceFormat.CSV:
            # Try actual CSV parsing (header row + first data row).
            reader = csv.DictReader(io.StringIO(raw))
            row = next(reader, None)
            if row:
                fields = {k: str(v)[:100] for k, v in row.items()}
        if not fields and format == SourceFormat.HL7V2:
            # Rough field extraction from HL7v2 pipe-delimited segments.
            for line in raw.splitlines():
                seg = line.split("|")
                if len(seg) > 1:
                    segment_id = seg[0]
                    for i, val in enumerate(seg[1:], 1):
                        if val:
                            fields[f"{segment_id}.{i}"] = val[:100]
    except Exception:
        pass

    return SourceSchema(
        format=format,
        name=name,
        fields=fields,
        sample_size=1,
        raw_excerpt=raw[:500] if raw else None,
    )
