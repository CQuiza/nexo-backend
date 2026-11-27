from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Page[ItemT]:
    items: list[ItemT]
    total: int
    limit: int
    offset: int = 0


@dataclass(frozen=True)
class PageParams:
    limit: int = 50
    offset: int = 0
    query: str | None = None

    def __post_init__(self) -> None:
        if self.limit < 1 or self.limit > 200:
            raise ValueError("limit debe estar entre 1 y 200")
        if self.offset < 0:
            raise ValueError("offset no puede ser negativo")


@dataclass(frozen=True)
class Cursor:
    value: str | None = None
    limit: int = field(default=100)

    def __post_init__(self) -> None:
        if self.limit < 1 or self.limit > 1000:
            raise ValueError("limit debe estar entre 1 y 1000")
