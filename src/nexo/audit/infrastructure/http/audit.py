from __future__ import annotations

import csv
import io
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.audit.infrastructure.models import AuditEventModel
from nexo.audit.infrastructure.repositories import AuditQueryRepository
from nexo.authorization.infrastructure.http.dependencies import (
    current_actor,
    require_permission,
)
from nexo.bootstrap.container import get_platform_session
from nexo.identity.infrastructure.http.dependencies import get_tenant_session
from nexo.tenancy.domain.tenant import PlatformActor
from nexo.tenancy.infrastructure.http.dependencies import require_platform_admin

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])
platform_router = APIRouter(prefix="/api/v1/platform/audit", tags=["platform-audit"])


def _item(row: AuditEventModel) -> dict:
    return {
        "id": row.id,
        "tenant_id": str(row.tenant_id) if row.tenant_id else None,
        "actor_type": row.actor_type,
        "actor_id": str(row.actor_id) if row.actor_id else None,
        "actor_label": row.actor_label,
        "action": row.action,
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "before": row.before,
        "after": row.after,
        "request_id": row.request_id,
        "ip": row.ip,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def _query(
    session: AsyncSession,
    *,
    tenant_id: UUID | None,
    actor: str | None,
    action: str | None,
    entity_type: str | None,
    entity_id: str | None,
    request_id: str | None,
    date_from: datetime | None,
    date_to: datetime | None,
    limit: int,
    offset: int,
) -> tuple[list[dict], int]:
    rows, total = await AuditQueryRepository(session).list_events(
        tenant_id=tenant_id,
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        request_id=request_id,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )
    return [_item(row) for row in rows], total


@router.get("/events", summary="Eventos de auditoría del tenant")
async def list_events(
    request: Request,
    actor: str | None = Query(default=None, max_length=200),
    action: str | None = Query(default=None, max_length=120),
    entity_type: str | None = Query(default=None, max_length=80),
    entity_id: str | None = Query(default=None, max_length=80),
    request_id: str | None = Query(default=None, max_length=64),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("audit:read")),
) -> dict:
    current = current_actor(request)
    items, total = await _query(
        session,
        tenant_id=current.tenant_id,
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        request_id=request_id,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/events/export", summary="Exportar auditoría CSV")
async def export_events(
    request: Request,
    actor: str | None = Query(default=None, max_length=200),
    action: str | None = Query(default=None, max_length=120),
    entity_type: str | None = Query(default=None, max_length=80),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    session: AsyncSession = Depends(get_tenant_session),
    _: object = Depends(require_permission("audit:read")),
) -> Response:
    current = current_actor(request)
    rows = await AuditQueryRepository(session).export_events(
        tenant_id=current.tenant_id,
        actor=actor,
        action=action,
        entity_type=entity_type,
        date_from=date_from,
        date_to=date_to,
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        ["id", "fecha", "actor", "tipo_actor", "accion", "entidad", "entity_id", "request_id"]
    )
    for row in rows:
        writer.writerow(
            [
                row.id,
                row.created_at.isoformat() if row.created_at else "",
                row.actor_label or "",
                row.actor_type,
                row.action,
                row.entity_type,
                row.entity_id or "",
                row.request_id or "",
            ]
        )
    return Response(
        content=output.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="auditoria.csv"'},
    )


@platform_router.get("/events", summary="Auditoría global de plataforma")
async def platform_events(
    tenant_id: UUID | None = Query(default=None),
    actor: str | None = Query(default=None, max_length=200),
    action: str | None = Query(default=None, max_length=120),
    entity_type: str | None = Query(default=None, max_length=80),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_platform_session),
    _actor: PlatformActor = Depends(require_platform_admin),
) -> dict:
    items, total = await _query(
        session,
        tenant_id=tenant_id,
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=None,
        request_id=None,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}
