from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.audit.infrastructure.service import AuditService
from nexo.authorization.infrastructure.http.dependencies import require_permission
from nexo.bootstrap.container import get_session
from nexo.bootstrap.logging import get_request_id
from nexo.catalog.domain.schema import HEX_COLOR_RE
from nexo.shared.domain.errors import ConflictError, NotFoundError, ValidationError
from nexo.shared.infrastructure.outbox import OutboxRepository
from nexo.tenancy.application.usage import tenant_usage_counts
from nexo.tenancy.domain.tenant import TenantBranding, TenantContext
from nexo.tenancy.infrastructure.http.dependencies import require_tenant
from nexo.tenancy.infrastructure.http.schemas import (
    TenantBrandingSchema,
    TenantContextResponse,
    TenantLimitsSchema,
    TenantSettingsUpdateRequest,
    UsageResponse,
)
from nexo.tenancy.infrastructure.models import TenantDomainModel
from nexo.tenancy.infrastructure.repositories import TenantRepository

router = APIRouter(
    prefix="/api/v1/tenant",
    tags=["tenant"],
    dependencies=[Depends(require_tenant)],
)


@router.get("", response_model=TenantContextResponse, summary="Tenant actual")
async def current_tenant(
    tenant: TenantContext = Depends(require_tenant),
) -> TenantContextResponse:
    return TenantContextResponse(
        id=tenant.id,
        slug=tenant.slug,
        name=tenant.name,
        status=tenant.status,
        branding=TenantBrandingSchema.from_dict(tenant.branding, fallback_name=tenant.name),
        limits=TenantLimitsSchema.model_validate(tenant.limits),
        impersonated_by=tenant.impersonated_by,
    )


@router.get("/settings", summary="Configuración del tenant")
async def get_tenant_settings(
    session: AsyncSession = Depends(get_session),
    tenant: TenantContext = Depends(require_tenant),
    _: object = Depends(require_permission("tenant:read")),
) -> dict:
    repo = TenantRepository(session)
    current = await repo.get(tenant.id)
    if current is None:
        raise NotFoundError("Tenant no encontrado.")
    primary = (
        await session.execute(
            select(TenantDomainModel).where(
                TenantDomainModel.tenant_id == current.id,
                TenantDomainModel.is_primary.is_(True),
            )
        )
    ).scalar_one_or_none()
    return {
        "id": str(current.id),
        "slug": current.slug,
        "name": current.name,
        "status": current.status.value,
        "primary_domain": primary.domain if primary else None,
        "settings": current.settings,
        "branding": current.branding.to_dict(),
        "limits": current.limits.to_dict(),
    }


@router.patch("/settings", summary="Actualizar configuración y branding")
async def update_tenant_settings(
    payload: TenantSettingsUpdateRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
    tenant: TenantContext = Depends(require_tenant),
    _: object = Depends(require_permission("tenant:manage")),
) -> dict:
    repo = TenantRepository(session)
    current = await repo.get(tenant.id)
    if current is None:
        raise NotFoundError("Tenant no encontrado.")
    before = {
        "name": current.name,
        "slug": current.slug,
        "settings": current.settings,
        "branding": current.branding.to_dict(),
    }
    if payload.slug is not None and payload.slug != current.slug:
        existing = await repo.get_by_slug(payload.slug)
        if existing is not None and existing.id != current.id:
            raise ConflictError("El slug ya está en uso.")
    if payload.name is not None:
        current.name = payload.name.strip()
    if payload.slug is not None:
        current.slug = payload.slug
    if payload.timezone is not None:
        current.settings = {**current.settings, "timezone": payload.timezone}
    if payload.default_license is not None:
        current.settings = {**current.settings, "default_license": payload.default_license}
    if payload.legal is not None:
        current.settings = {
            **current.settings,
            "legal": payload.legal.model_dump(),
        }
    if payload.api_cors_origins is not None:
        current.settings = {
            **current.settings,
            "api_cors_origins": payload.api_cors_origins,
        }
    if payload.branding is not None:
        for color in (payload.branding.primary_color, payload.branding.accent_color):
            if not HEX_COLOR_RE.match(color):
                raise ValidationError("Los colores deben usar #RRGGBB.")
        for url in (payload.branding.logo_url, payload.branding.favicon_url):
            if url and not url.startswith(("http://", "https://")):
                raise ValidationError("El logo y favicon deben ser URLs http(s).")
        current.branding = TenantBranding(**payload.branding.model_dump())
    await repo.update(current)
    primary = None
    if payload.primary_domain is not None:
        domain_value = payload.primary_domain.strip().lower()
        if not domain_value:
            raise ValidationError("El dominio no puede estar vacío.")
        occupied = (
            await session.execute(
                select(TenantDomainModel).where(TenantDomainModel.domain == domain_value)
            )
        ).scalar_one_or_none()
        if occupied is not None and occupied.tenant_id != current.id:
            raise ConflictError("El dominio ya está en uso.")
        primary = (
            await session.execute(
                select(TenantDomainModel).where(
                    TenantDomainModel.tenant_id == current.id,
                    TenantDomainModel.is_primary.is_(True),
                )
            )
        ).scalar_one_or_none()
        if primary is not None:
            primary.domain = domain_value
        else:
            primary = TenantDomainModel(
                id=__import__("uuid").uuid4(),
                tenant_id=current.id,
                domain=domain_value,
                is_primary=True,
            )
            session.add(primary)
        await session.flush()
    await AuditService(session).record(
        tenant_id=current.id,
        actor_type="user",
        actor_id=getattr(getattr(request.state, "principal", None), "user", None)
        and getattr(request.state.principal.user, "id", None),
        actor_label=tenant.impersonated_by or "tenant-admin",
        action="tenant.settings_updated",
        entity_type="tenant",
        entity_id=str(current.id),
        before=before,
        after={
            "name": current.name,
            "slug": current.slug,
            "settings": current.settings,
            "branding": current.branding.to_dict(),
        },
        request_id=get_request_id(),
    )
    await OutboxRepository(session).append(
        current.id, "tenant.branding_updated", {"tenant_id": str(current.id)}
    )
    return {
        "id": str(current.id),
        "slug": current.slug,
        "name": current.name,
        "status": current.status.value,
        "primary_domain": primary.domain if primary else None,
        "settings": current.settings,
        "branding": current.branding.to_dict(),
        "limits": current.limits.to_dict(),
    }


@router.get("/usage", response_model=UsageResponse, summary="Uso del tenant")
async def tenant_usage(
    session: AsyncSession = Depends(get_session),
    tenant: TenantContext = Depends(require_tenant),
    _: object = Depends(require_permission("tenant:read")),
) -> UsageResponse:
    repo = TenantRepository(session)
    current = await repo.get(tenant.id)
    if current is None:
        raise NotFoundError("Tenant no encontrado.")
    return UsageResponse(
        limits=TenantLimitsSchema.from_domain(current.limits),
        usage=await tenant_usage_counts(session, tenant.id),
    )
