from __future__ import annotations

import json
from datetime import UTC
from email.utils import format_datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.bootstrap.container import get_session
from nexo.bootstrap.settings import Settings
from nexo.publication.api.application.service import PublicApiService
from nexo.publication.api.infrastructure.auth import (
    ApiKeyPrincipal,
    require_scope,
)
from nexo.tenancy.domain.tenant import TenantContext
from nexo.tenancy.infrastructure.http.dependencies import require_tenant

router = APIRouter(prefix="/api/v1/public-api", tags=["public-api"])


def _service(request: Request, session: AsyncSession) -> PublicApiService:
    settings: Settings = request.app.state.container.settings
    return PublicApiService(session, settings)


def _cache_headers(response: Response, *, etag: str, last_modified: str | None) -> None:
    response.headers["ETag"] = f'"{etag}"'
    response.headers["Cache-Control"] = "public, max-age=60"
    if last_modified:
        response.headers["Last-Modified"] = last_modified


@router.get(
    "/datasets",
    response_model=None,
    summary="Catálogo público para consumidores",
)
async def list_datasets(
    request: Request,
    response: Response,
    q: str | None = Query(default=None, max_length=200),
    tag: str | None = Query(default=None, max_length=60),
    category_id: UUID | None = Query(default=None),
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    tenant: TenantContext = Depends(require_tenant),
    principal: ApiKeyPrincipal = Depends(require_scope("catalog:read")),
    session: AsyncSession = Depends(get_session),
) -> dict | Response:
    del principal
    payload = await _service(request, session).list_datasets(
        tenant.id,
        q=q,
        tag=tag,
        category_id=category_id,
        limit=limit,
        offset=offset,
    )
    etag = f'"{payload["etag"]}"'
    stamp = payload["last_modified"]
    last_modified = format_datetime(stamp.astimezone(UTC), usegmt=True) if stamp else None
    _cache_headers(response, etag=payload["etag"], last_modified=last_modified)
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=dict(response.headers))
    payload.pop("etag")
    return payload


@router.get(
    "/datasets/{slug}",
    response_model=None,
    summary="Detalle público de un dataset para consumidores",
)
async def dataset_detail(
    slug: str,
    request: Request,
    response: Response,
    tenant: TenantContext = Depends(require_tenant),
    principal: ApiKeyPrincipal = Depends(require_scope("catalog:read")),
    session: AsyncSession = Depends(get_session),
) -> dict | Response:
    del principal
    payload = await _service(request, session).dataset_detail(tenant.id, slug)
    etag = f'"{payload["etag"]}"'
    stamp = payload["last_modified"]
    last_modified = format_datetime(stamp.astimezone(UTC), usegmt=True) if stamp else None
    _cache_headers(response, etag=payload["etag"], last_modified=last_modified)
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=dict(response.headers))
    payload.pop("etag")
    payload["last_modified"] = stamp.isoformat() if stamp else None
    return payload


@router.get(
    "/datasets/{slug}/records",
    response_model=None,
    summary="Registros públicos con cursor, filtros y formatos",
)
async def records(
    slug: str,
    request: Request,
    response: Response,
    format: str = Query(default="json", pattern="^(json|csv|geojson)$"),
    q: str | None = Query(default=None, max_length=300),
    filter: list[str] | None = Query(default=None),
    bbox: str | None = Query(default=None),
    sort: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    tenant: TenantContext = Depends(require_tenant),
    principal: ApiKeyPrincipal = Depends(require_scope("records:read")),
    session: AsyncSession = Depends(get_session),
) -> Response:
    del principal
    service = _service(request, session)
    payload, etag, last_modified = await service.records(
        tenant.id,
        slug,
        filters=filter,
        q=q,
        bbox=bbox,
        sort=sort,
        cursor=cursor,
        limit=limit,
        fmt=format,
        if_none_match=request.headers.get("if-none-match"),
    )
    headers = {
        "ETag": f'"{etag}"',
        "Last-Modified": last_modified,
        "Cache-Control": "public, max-age=60",
    }
    if payload is None:
        return Response(status_code=304, headers=headers)
    if format == "csv":
        media_type = "text/csv; charset=utf-8"
    elif format == "geojson":
        media_type = "application/geo+json"
    else:
        media_type = "application/json"
    return Response(
        content=payload if isinstance(payload, bytes) else json.dumps(payload),
        media_type=media_type,
        headers=headers,
    )


@router.get(
    "/catalog.jsonld",
    response_model=None,
    summary="Catálogo DCAT en JSON-LD",
)
async def catalog_jsonld(
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    principal: ApiKeyPrincipal = Depends(require_scope("catalog:read")),
    session: AsyncSession = Depends(get_session),
) -> dict | Response:
    del principal
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("host", "localhost")
    return await _service(request, session).catalog_jsonld(tenant.id, f"{scheme}://{host}")


@router.get(
    "/stats",
    response_model=None,
    summary="Estadísticas públicas agregadas",
)
async def stats(
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    principal: ApiKeyPrincipal = Depends(require_scope("stats:read")),
    session: AsyncSession = Depends(get_session),
) -> dict | Response:
    del principal
    return await _service(request, session).stats(tenant.id)
