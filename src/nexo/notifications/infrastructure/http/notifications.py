from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.identity.domain.models import Principal
from nexo.identity.infrastructure.http.dependencies import (
    get_tenant_session,
    require_authenticated,
)
from nexo.notifications.application.service import NotificationService
from nexo.notifications.infrastructure.http.schemas import PreferencesUpdate
from nexo.notifications.infrastructure.models import NotificationModel
from nexo.notifications.infrastructure.services import NotificationServices
from nexo.shared.domain.errors import NotFoundError

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


def _service(request: Request, session: AsyncSession) -> NotificationService:
    services: NotificationServices = request.app.state.container.notifications
    return services.service(session)


def _item(row: NotificationModel) -> dict:
    return {
        "id": str(row.id),
        "type": row.type,
        "title": row.title,
        "body": row.body,
        "payload": row.payload or {},
        "href": (row.payload or {}).get("href"),
        "read_at": row.read_at.isoformat() if row.read_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.get("", summary="Listar notificaciones")
async def list_notifications(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    unread_only: bool = Query(default=False),
    principal: Principal = Depends(require_authenticated),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict:
    rows, total, unread = await _service(request, session).list_notifications(
        principal.tenant_id or principal.user.id,
        principal.user.id,
        limit=limit,
        offset=offset,
        unread_only=unread_only,
    )
    return {
        "items": [_item(row) for row in rows],
        "total": total,
        "unread": unread,
        "limit": limit,
        "offset": offset,
    }


@router.get("/unread-count", summary="Contador de no leídas")
async def unread_count(
    request: Request,
    principal: Principal = Depends(require_authenticated),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict:
    tenant_id = principal.tenant_id or principal.user.id
    return {"unread": await _service(request, session).unread_count(tenant_id, principal.user.id)}


@router.post("/{notification_id}/read", summary="Marcar notificación leída")
async def mark_read(
    notification_id: UUID,
    request: Request,
    principal: Principal = Depends(require_authenticated),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict:
    tenant_id = principal.tenant_id or principal.user.id
    changed = await _service(request, session).mark_read(
        tenant_id, principal.user.id, notification_id
    )
    if not changed:
        raise NotFoundError("Notificación no encontrada.")
    return {"read": True}


@router.post("/read-all", summary="Marcar todas como leídas")
async def mark_all(
    request: Request,
    principal: Principal = Depends(require_authenticated),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict:
    tenant_id = principal.tenant_id or principal.user.id
    return {"updated": await _service(request, session).mark_all(tenant_id, principal.user.id)}


@router.get("/preferences", summary="Preferencias de notificación")
async def get_preferences(
    request: Request,
    principal: Principal = Depends(require_authenticated),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[dict]:
    tenant_id = principal.tenant_id or principal.user.id
    views = await _service(request, session).preference_views(tenant_id, principal.user.id)
    return [
        {
            "type": item.type,
            "in_app": item.in_app,
            "email": item.email,
            "critical": item.critical,
        }
        for item in views
    ]


@router.put("/preferences", summary="Actualizar preferencias")
async def update_preferences(
    payload: PreferencesUpdate,
    request: Request,
    principal: Principal = Depends(require_authenticated),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[dict]:
    tenant_id = principal.tenant_id or principal.user.id
    service = _service(request, session)
    for item in payload.items:
        await service.set_preference(
            tenant_id, principal.user.id, item.type, in_app=item.in_app, email=item.email
        )
    views = await service.preference_views(tenant_id, principal.user.id)
    return [
        {
            "type": item.type,
            "in_app": item.in_app,
            "email": item.email,
            "critical": item.critical,
        }
        for item in views
    ]
