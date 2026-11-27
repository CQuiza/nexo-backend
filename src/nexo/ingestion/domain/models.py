from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    sample_type: str = "string"

    def as_dict(self) -> dict[str, str]:
        return {"name": self.name, "sample_type": self.sample_type}


@dataclass(frozen=True)
class ParsedRow:
    row_number: int
    values: dict[str, Any]
    geometry: dict[str, Any] | None = None


@dataclass
class ParseResult:
    format: str
    columns: list[ColumnInfo]
    rows: list[ParsedRow]
    total_rows: int
    warnings: list[str] = field(default_factory=list)
    truncated: bool = False


@dataclass
class StagedRow:
    row_number: int
    record_key: str
    attributes: dict[str, Any]
    geometry: dict[str, Any] | None
    errors: list[dict[str, str]]
    status: str
    operation: str = "insert"

    def as_dict(self) -> dict[str, Any]:
        return {
            "row_number": self.row_number,
            "record_key": self.record_key,
            "attributes": self.attributes,
            "geometry": self.geometry,
            "errors": self.errors,
            "status": self.status,
        }
