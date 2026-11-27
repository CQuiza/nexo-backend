from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ListQuery:
    limit: int
    offset: int
    query: str | None = None
