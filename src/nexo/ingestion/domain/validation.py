from __future__ import annotations

from typing import Any

from nexo.ingestion.domain.mapping import apply_mapping
from nexo.ingestion.domain.models import ParsedRow, StagedRow
from nexo.records.domain.validation import record_key, validate_record


def validate_batch(
    rows: list[ParsedRow], mapping: dict[str, Any], schema: dict[str, Any]
) -> tuple[list[StagedRow], dict[str, int]]:
    staged: list[StagedRow] = []
    seen: dict[str, int] = {}
    for row in rows:
        attributes, geometry, mapping_errors = apply_mapping(row, mapping, schema)
        errors: list[dict[str, str]] = list(mapping_errors)
        normalized: dict[str, Any] = {}
        key = ""
        if not mapping_errors:
            normalized, issues = validate_record(schema, attributes, geometry=geometry)
            errors.extend(issue.as_dict() for issue in issues)
            if not issues:
                key = record_key(schema, normalized)
                if key and key in seen:
                    errors.append(
                        {
                            "field": "unique_key",
                            "code": "duplicate",
                            "message": f"Clave duplicada en la fila {seen[key]}.",
                        }
                    )
                elif key:
                    seen[key] = row.row_number
        else:
            normalized = attributes
        staged.append(
            StagedRow(
                row_number=row.row_number,
                record_key=key,
                attributes=normalized,
                geometry=geometry,
                errors=errors,
                status="valid" if not errors else "invalid",
                operation=("upsert" if schema.get("upsert_mode") == "upsert" else "insert"),
            )
        )
    valid = sum(1 for row in staged if row.status == "valid")
    return staged, {
        "total": len(staged),
        "valid": valid,
        "invalid": len(staged) - valid,
        "skipped": 0,
    }
