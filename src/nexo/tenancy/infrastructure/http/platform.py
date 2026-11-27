from __future__ import annotations

import csv
import io
import json
import zipfile
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.audit.infrastructure.repositories import AuditQueryRepository
from nexo.audit.infrastructure.service import AuditService
from nexo.authorization.infrastructure.seeder import SystemRoleSeeder
from nexo.bootstrap.container import get_container, get_session
from nexo.bootstrap.logging import get_request_id
from nexo.catalog.infrastructure.models import DatasetModel
from nexo.records.infrastructure.models import RecordModel
from nexo.shared.domain.errors import ConflictError, NotFoundError, ValidationError
from nexo.shared.domain.pagination import PageParams
from nexo.shared.infrastructure.outbox import OutboxRepository
from nexo.tenancy.application.change_tenant import (
    ChangeTenantStatus,
    ChangeTenantStatusCommand,
    UpdateTenantLimits,
    UpdateTenantLimitsCommand,
)
from nexo.tenancy.application.provision_tenant import (
    ProvisionTenant,
    ProvisionTenantCommand,
)
from nexo.tenancy.application.start_impersonation import (
    StartImpersonation,
    StartImpersonationCommand,
)
from nexo.tenancy.application.usage import tenant_usage_counts
from nexo.tenancy.domain.tenant import TenantBranding, TenantLimits, TenantStatus
from nexo.tenancy.infrastructure.http.dependencies import (
    get_platform_actor,
    require_platform_admin,
)
from nexo.tenancy.infrastructure.http.schemas import (
    ImpersonationRequest,
    ImpersonationResponse,
    TenantCreateRequest,
    TenantLimitsSchema,
    TenantLimitsUpdateRequest,
    TenantListResponse,
    TenantResponse,
    TenantStatusRequest,
    UsageResponse,
)
from nexo.tenancy.infrastructure.repositories import (
    DependencyRepository,
    ImpersonationRepository,
    TenantDomainRepository,
    TenantRepository,
)

router = APIRouter(
    prefix="/api/v1/platform/tenants",
    tags=["platform"],
    dependencies=[Depends(require_platform_admin)],
)


def _repositories(
    session: AsyncSession,
) -> tuple[
    TenantRepository,
    TenantDomainRepository,
    DependencyRepository,
    ImpersonationRepository,
    AuditService,
    OutboxRepository,
]:
    return (
        TenantRepository(session),
        TenantDomainRepository(session),
        DependencyRepository(session),
        ImpersonationRepository(session),
        AuditService(session),
        OutboxRepository(session),
    )


@router.get("", response_model=TenantListResponse, summary="Listar tenants")
async def list_tenants(
    session: AsyncSession = Depends(get_session),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    q: str | None = Query(default=None, max_length=200),
    status_filter: TenantStatus | None = Query(default=None, alias="status"),
) -> TenantListResponse:
    params = PageParams(limit=limit, offset=offset, query=q)
    tenants_repo, domains_repo, *_ = _repositories(session)
    tenants, total = await tenants_repo.list(params, status=status_filter)
    domains = await domains_repo.get_primary_many([tenant.id for tenant in tenants])
    return TenantListResponse(
        items=[TenantResponse.from_domain(tenant, domains.get(tenant.id)) for tenant in tenants],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=TenantResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear tenant",
)
async def create_tenant(
    payload: TenantCreateRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> TenantResponse:
    container = get_container(request)
    actor = get_platform_actor(request)
    tenants_repo, domains_repo, dependencies_repo, _, audit, outbox = _repositories(session)
    provision = ProvisionTenant(
        tenants=tenants_repo,
        domains=domains_repo,
        dependencies=dependencies_repo,
        catalog=SystemRoleSeeder(session),
        audit=audit,
        outbox=outbox,
        clock=container.tenancy.clock,
    )
    limits = TenantLimits.from_dict(payload.limits.model_dump()) if payload.limits else None
    branding = TenantBranding(**payload.branding.model_dump()) if payload.branding else None
    tenant = await provision.execute(
        ProvisionTenantCommand(
            slug=payload.slug,
            name=payload.name,
            primary_domain=payload.primary_domain,
            root_domain=container.settings.public_root_domain,
            limits=limits,
            branding=branding,
            actor_label=actor.label,
            request_id=get_request_id(),
        )
    )
    domain = await domains_repo.get_primary(tenant.id)
    return TenantResponse.from_domain(tenant, domain.domain if domain else None)


@router.get("/{tenant_id}", response_model=TenantResponse, summary="Detalle de tenant")
async def get_tenant(
    tenant_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> TenantResponse:
    tenants_repo, domains_repo, *_ = _repositories(session)
    tenant = await tenants_repo.get(tenant_id)
    if tenant is None:
        raise NotFoundError("Tenant no encontrado.")
    domain = await domains_repo.get_primary(tenant.id)
    return TenantResponse.from_domain(tenant, domain.domain if domain else None)


async def _change_status(
    *,
    request: Request,
    session: AsyncSession,
    tenant_id: UUID,
    target: TenantStatus,
    reason: str | None,
) -> TenantResponse:
    container = get_container(request)
    actor = get_platform_actor(request)
    tenants_repo, domains_repo, _, _, audit, outbox = _repositories(session)
    use_case = ChangeTenantStatus(
        tenants=tenants_repo,
        audit=audit,
        outbox=outbox,
        clock=container.tenancy.clock,
    )
    tenant = await use_case.execute(
        ChangeTenantStatusCommand(
            tenant_id=tenant_id,
            target=target,
            reason=reason,
            actor_label=actor.label,
            request_id=get_request_id(),
        )
    )
    domain = await domains_repo.get_primary(tenant.id)
    return TenantResponse.from_domain(tenant, domain.domain if domain else None)


@router.post("/{tenant_id}/suspend", response_model=TenantResponse)
async def suspend_tenant(
    tenant_id: UUID,
    request: Request,
    payload: TenantStatusRequest | None = None,
    session: AsyncSession = Depends(get_session),
) -> TenantResponse:
    return await _change_status(
        request=request,
        session=session,
        tenant_id=tenant_id,
        target=TenantStatus.SUSPENDED,
        reason=payload.reason if payload else None,
    )


@router.post("/{tenant_id}/activate", response_model=TenantResponse)
async def activate_tenant(
    tenant_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> TenantResponse:
    return await _change_status(
        request=request,
        session=session,
        tenant_id=tenant_id,
        target=TenantStatus.ACTIVE,
        reason=None,
    )


@router.post("/{tenant_id}/archive", response_model=TenantResponse)
async def archive_tenant(
    tenant_id: UUID,
    request: Request,
    payload: TenantStatusRequest | None = None,
    session: AsyncSession = Depends(get_session),
) -> TenantResponse:
    return await _change_status(
        request=request,
        session=session,
        tenant_id=tenant_id,
        target=TenantStatus.ARCHIVED,
        reason=payload.reason if payload else None,
    )


@router.get("/{tenant_id}/export", summary="Exportar datos del tenant")
async def export_tenant(
    tenant_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> Response:
    tenants_repo, *_ = _repositories(session)
    tenant = await tenants_repo.get(tenant_id)
    if tenant is None:
        raise NotFoundError("Tenant no encontrado.")
    datasets = list(
        (
            await session.scalars(select(DatasetModel).where(DatasetModel.tenant_id == tenant_id))
        ).all()
    )
    records = list(
        (
            await session.execute(
                select(
                    RecordModel.dataset_id,
                    RecordModel.record_key,
                    RecordModel.attributes,
                    func.ST_AsGeoJSON(RecordModel.geometry).label("geometry"),
                )
                .where(RecordModel.tenant_id == tenant_id)
                .limit(50_000)
            )
        ).all()
    )
    audit = await AuditQueryRepository(session).export_events(tenant_id=tenant_id, limit=50_000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "tenant.json",
            json.dumps(
                {
                    "id": str(tenant.id),
                    "slug": tenant.slug,
                    "name": tenant.name,
                    "status": tenant.status.value,
                    "settings": tenant.settings,
                    "branding": tenant.branding.to_dict(),
                    "limits": tenant.limits.to_dict(),
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
        archive.writestr(
            "datasets.json",
            json.dumps(
                [
                    {
                        "id": str(item.id),
                        "slug": item.slug,
                        "name": item.name,
                        "description": item.description,
                        "visibility": item.visibility,
                        "status": item.status,
                        "license": item.license,
                        "tags": item.tags,
                        "dcat": item.dcat,
                    }
                    for item in datasets
                ],
                ensure_ascii=False,
                indent=2,
            ),
        )
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["dataset_id", "record_key", "attributes", "geometry"])
        for row in records:
            writer.writerow(
                [
                    row.dataset_id,
                    row.record_key,
                    json.dumps(row.attributes, ensure_ascii=False, default=str),
                    row.geometry or "",
                ]
            )
        archive.writestr("records.csv", output.getvalue())
        archive.writestr(
            "audit.csv",
            "id,created_at,actor,action,entity_type,entity_id,request_id\n"
            + "\n".join(
                f"{row.id},{row.created_at.isoformat() if row.created_at else ''},"
                f"{(row.actor_label or '').replace(',', ' ')},"
                f"{row.action},{row.entity_type},{row.entity_id or ''},{row.request_id or ''}"
                for row in audit
            ),
        )
        archive.writestr(
            "manifest.json",
            json.dumps(
                {
                    "tenant_id": str(tenant.id),
                    "datasets": len(datasets),
                    "records": len(records),
                    "audit_events": len(audit),
                    "note": "Export completo generado por la consola de plataforma.",
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{tenant.slug}-export.zip"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/{tenant_id}", summary="Eliminar tenant archivado")
async def delete_tenant(
    tenant_id: UUID,
    request: Request,
    confirm: str = Query(default="", max_length=100),
    session: AsyncSession = Depends(get_session),
) -> dict:
    tenants_repo, _, _, _, audit, _ = _repositories(session)
    tenant = await tenants_repo.get(tenant_id)
    if tenant is None:
        raise NotFoundError("Tenant no encontrado.")
    if tenant.status != TenantStatus.ARCHIVED:
        raise ConflictError("El tenant debe estar archivado antes de eliminarse.")
    if confirm != tenant.slug:
        raise ValidationError("La confirmación debe coincidir con el slug del tenant.")
    await audit.record(
        tenant_id=None,
        actor_type="platform_admin",
        action="tenant.deleted",
        entity_type="tenant",
        entity_id=str(tenant.id),
        before={"slug": tenant.slug, "name": tenant.name},
    )
    # Eliminar a través del modelo para conservar cascadas.
    from nexo.tenancy.infrastructure.models import TenantModel

    row = await session.get(TenantModel, tenant_id)
    if row is not None:
        await session.delete(row)
        await session.flush()
    return {"message": "Tenant eliminado."}


@router.patch("/{tenant_id}/limits", response_model=TenantResponse)
async def update_limits(
    tenant_id: UUID,
    payload: TenantLimitsUpdateRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> TenantResponse:
    container = get_container(request)
    actor = get_platform_actor(request)
    tenants_repo, domains_repo, _, _, audit, outbox = _repositories(session)
    current = await tenants_repo.get(tenant_id)
    if current is None:
        raise NotFoundError("Tenant no encontrado.")
    use_case = UpdateTenantLimits(
        tenants=tenants_repo,
        audit=audit,
        outbox=outbox,
        clock=container.tenancy.clock,
    )
    tenant = await use_case.execute(
        UpdateTenantLimitsCommand(
            tenant_id=tenant_id,
            limits=payload.merged(current.limits),
            actor_label=actor.label,
            request_id=get_request_id(),
        )
    )
    domain = await domains_repo.get_primary(tenant.id)
    return TenantResponse.from_domain(tenant, domain.domain if domain else None)


@router.get("/{tenant_id}/usage", response_model=UsageResponse)
async def tenant_usage(
    tenant_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> UsageResponse:
    tenants_repo, *_ = _repositories(session)
    tenant = await tenants_repo.get(tenant_id)
    if tenant is None:
        raise NotFoundError("Tenant no encontrado.")
    return UsageResponse(
        limits=TenantLimitsSchema.from_domain(tenant.limits),
        usage=await tenant_usage_counts(session, tenant.id),
    )


@router.post("/{tenant_id}/impersonate", response_model=ImpersonationResponse)
async def impersonate_tenant(
    tenant_id: UUID,
    payload: ImpersonationRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> ImpersonationResponse:
    container = get_container(request)
    actor = get_platform_actor(request)
    tenants_repo, domains_repo, _, impersonations, audit, _ = _repositories(session)
    use_case = StartImpersonation(
        tenants=tenants_repo,
        impersonations=impersonations,
        audit=audit,
        clock=container.tenancy.clock,
    )
    grant = await use_case.execute(
        StartImpersonationCommand(
            tenant_id=tenant_id,
            reason=payload.reason,
            actor_label=actor.label,
            ttl_minutes=payload.ttl_minutes or container.settings.impersonation_ttl_minutes,
            request_id=get_request_id(),
        )
    )
    domain = await domains_repo.get_primary(grant.tenant.id)
    return ImpersonationResponse(
        token=grant.token,
        expires_at=grant.expires_at,
        tenant=TenantResponse.from_domain(grant.tenant, domain.domain if domain else None),
    )
