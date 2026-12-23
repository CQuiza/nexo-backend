from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.analytics.application.service import AnalyticsService
from nexo.analytics.infrastructure.http.schemas import (
    DashboardCreate,
    DashboardUpdate,
    ExportRequest,
    PreviewRequest,
    WidgetCreate,
    WidgetUpdate,
)
from nexo.analytics.infrastructure.services import AnalyticsServices
from nexo.authorization.domain.models import Actor
from nexo.bootstrap.container import get_platform_session
from nexo.bootstrap.logging import get_request_id
from nexo.catalog.infrastructure.http.dependencies import catalog_actor
from nexo.identity.infrastructure.http.dependencies import get_tenant_session
from nexo.tenancy.domain.tenant import TenantContext
from nexo.tenancy.infrastructure.http.dependencies import require_tenant

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])
public_router = APIRouter(prefix="/api/v1/public/analytics", tags=["public-analytics"])


def _service(request: Request, session: AsyncSession) -> AnalyticsService:
    services: AnalyticsServices = request.app.state.container.analytics
    return services.service(session)


@router.get("/dashboards", summary="Listar tableros")
async def list_dashboards(
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> list[dict]:
    return await _service(request, session).list_dashboards(actor)


@router.post("/dashboards", summary="Crear tablero", status_code=201)
async def create_dashboard(
    payload: DashboardCreate,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).create(
        actor,
        slug=payload.slug,
        title=payload.title,
        description=payload.description,
        visibility=payload.visibility,
        layout=payload.layout,
        filters=payload.filters,
        request_id=get_request_id(),
    )


@router.get("/dashboards/{dashboard_id}", summary="Detalle de tablero")
async def dashboard_detail(
    dashboard_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).detail(actor, dashboard_id)


@router.patch("/dashboards/{dashboard_id}", summary="Editar tablero")
async def update_dashboard(
    dashboard_id: UUID,
    payload: DashboardUpdate,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).update(
        actor,
        dashboard_id,
        slug=payload.slug,
        title=payload.title,
        description=payload.description,
        visibility=payload.visibility,
        layout=payload.layout,
        filters=payload.filters,
        request_id=get_request_id(),
    )


@router.post("/dashboards/{dashboard_id}/widgets", summary="Agregar widget", status_code=201)
async def add_widget(
    dashboard_id: UUID,
    payload: WidgetCreate,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).add_widget(
        actor,
        dashboard_id,
        widget_type=payload.type,
        title=payload.title,
        description=payload.description,
        dataset_id=payload.dataset_id,
        config=payload.config,
        width=payload.width,
        request_id=get_request_id(),
    )


@router.patch("/widgets/{widget_id}", summary="Editar widget")
async def update_widget(
    widget_id: UUID,
    payload: WidgetUpdate,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).update_widget(
        actor,
        widget_id,
        title=payload.title,
        description=payload.description,
        config=payload.config,
        width=payload.width,
        request_id=get_request_id(),
    )


@router.delete("/widgets/{widget_id}", status_code=204, summary="Eliminar widget")
async def delete_widget(
    widget_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> Response:
    await _service(request, session).delete_widget(actor, widget_id, request_id=get_request_id())
    return Response(status_code=204)


@router.post("/preview", summary="Previsualizar widget sin guardar")
async def preview_widget(
    payload: PreviewRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).preview(
        actor,
        dataset_id=payload.dataset_id,
        widget_type=payload.type,
        config=payload.config,
        filters=payload.filters,
    )


@router.get("/dashboards/{dashboard_id}/data", summary="Datos de los widgets")
async def dashboard_data(
    dashboard_id: UUID,
    request: Request,
    filter: list[str] | None = Query(default=None),
    refresh: bool = Query(default=False),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).data(
        actor, dashboard_id, filters=filter, refresh=refresh
    )


@router.post("/dashboards/{dashboard_id}/publish", summary="Publicar tablero")
async def publish_dashboard(
    dashboard_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).publish(
        actor, dashboard_id, request_id=get_request_id()
    )


@router.post("/dashboards/{dashboard_id}/archive", summary="Archivar tablero")
async def archive_dashboard(
    dashboard_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).archive(
        actor, dashboard_id, request_id=get_request_id()
    )


@router.post("/dashboards/{dashboard_id}/exports", summary="Solicitar exportación")
async def request_export(
    dashboard_id: UUID,
    payload: ExportRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).request_export(
        actor,
        dashboard_id,
        fmt=payload.format,
        widget_id=payload.widget_id,
        filters=payload.filters,
        request_id=get_request_id(),
    )


@router.get("/exports/{export_id}", summary="Estado de exportación")
async def export_status(
    export_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> dict:
    return await _service(request, session).export_status(actor, export_id)


@router.get("/exports/{export_id}/download", summary="Descargar exportación")
async def download_export(
    export_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> Response:
    content_type, filename, content = await _service(request, session).download(actor, export_id)
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@public_router.get("/dashboards", summary="Tableros públicos")
async def public_dashboards(
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> list[dict]:
    return await _service(request, session).public_list(tenant.id)


@public_router.get("/dashboards/{slug}", summary="Tablero público")
async def public_dashboard(
    slug: str,
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> dict:
    return await _service(request, session).public_data(tenant.id, slug)
