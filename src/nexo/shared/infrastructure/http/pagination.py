from __future__ import annotations

from typing import Any

from fastapi import Query

from nexo.shared.domain.pagination import PageParams


def page_params(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    q: str | None = Query(default=None, max_length=200),
) -> PageParams:
    return PageParams(limit=limit, offset=offset, query=q)


def page_dict(items: list[Any], total: int, params: PageParams) -> dict[str, Any]:
    return {
        "items": items,
        "total": total,
        "limit": params.limit,
        "offset": params.offset,
    }
