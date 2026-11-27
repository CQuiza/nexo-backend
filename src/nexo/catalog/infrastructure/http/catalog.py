from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.domain.models import Actor
from nexo.bootstrap.container import get_platform_session
from nexo.bootstrap.logging import get_request_id
from nexo.catalog.application.commands import (
    CreateCategoryCommand,
    CreateDatasetCommand,
    CreateVersionCommand,
    DatasetDetail,
    UpdateDatasetCommand,
    ValidateSchemaCommand,
)
from nexo.catalog.application.service import CatalogService
from nexo.catalog.infrastructure.http.dependencies import catalog_actor
from nexo.catalog.infrastructure.http.schemas import (
    CatalogItemResponse,
    CatalogListResponse,
    CategoryCreateRequest,
    CategoryResponse,
    DatasetCreateRequest,
    DatasetCreateResponse,
    DatasetDetailResponse,
    DatasetResponse,
    DatasetUpdateRequest,
    FieldResponse,
    PublicDatasetResponse,
    SchemaIssue,
    SchemaUpdateRequest,
    SchemaValidateRequest,
    SchemaValidateResponse,
    VersionCreateRequest,
    VersionDetailResponse,
    VersionResponse,
    VersionSummary,
)
from nexo.catalog.infrastructure.services import CatalogServices
from nexo.identity.infrastructure.http.dependencies import get_tenant_session
from nexo.shared.domain.pagination import PageParams
from nexo.tenancy.domain.tenant import TenantContext
from nexo.tenancy.infrastructure.http.dependencies import client_meta, require_tenant

router = APIRouter(prefix="/api/v1/catalog", tags=["catalog"])
public_router = APIRouter(prefix="/api/v1/public/catalog", tags=["public-catalog"])


def _service(request: Request, session: AsyncSession) -> CatalogService:
    services: CatalogServices = request.app.state.container.catalog
    return services.service(session)


def _detail(detail: DatasetDetail) -> DatasetDetailResponse:
    return DatasetDetailResponse(
        dataset=DatasetResponse.from_domain(detail.dataset),
        versions=[VersionSummary.from_domain(item) for item in detail.versions],
        published=VersionResponse.from_domain(detail.published) if detail.published else None,
        draft=VersionResponse.from_domain(detail.draft) if detail.draft else None,
        fields=[FieldResponse.from_domain(field) for field in detail.fields],
    )


@router.get("/categories", response_model=list[CategoryResponse], summary="Categorías")
async def list_categories(
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> list[CategoryResponse]:
    categories = await _service(request, session).list_categories(actor)
    return [CategoryResponse.from_domain(item) for item in categories]


@router.post("/categories", response_model=CategoryResponse, summary="Crear categoría")
async def create_category(
    payload: CategoryCreateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> CategoryResponse:
    ip, user_agent = client_meta(request)
    category = await _service(request, session).create_category(
        actor,
        CreateCategoryCommand(
            key=payload.key,
            name=payload.name,
            description=payload.description,
            position=payload.position,
        ),
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return CategoryResponse.from_domain(category)


@router.get("/datasets", response_model=CatalogListResponse, summary="Catálogo interno")
async def list_datasets(
    request: Request,
    q: str | None = Query(default=None, max_length=200),
    status: str | None = Query(default=None),
    visibility: str | None = Query(default=None),
    dependency_id: UUID | None = Query(default=None),
    category_id: UUID | None = Query(default=None),
    tag: str | None = Query(default=None, max_length=60),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> CatalogListResponse:
    items, total = await _service(request, session).list_datasets(
        actor,
        PageParams(limit=limit, offset=offset, query=q),
        status=status,
        visibility=visibility,
        dependency_id=dependency_id,
        category_id=category_id,
        tag=tag,
    )
    return CatalogListResponse(
        items=[
            CatalogItemResponse(
                dataset=DatasetResponse.from_domain(item.dataset),
                published_version=(
                    VersionSummary.from_domain(item.published_version)
                    if item.published_version
                    else None
                ),
                draft_version=(
                    VersionSummary.from_domain(item.draft_version) if item.draft_version else None
                ),
                field_count=item.field_count,
            )
            for item in items
        ],
        total=total,
    )


@router.post("/datasets", response_model=DatasetCreateResponse, summary="Crear dataset")
async def create_dataset(
    payload: DatasetCreateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> DatasetCreateResponse:
    ip, user_agent = client_meta(request)
    dataset, draft = await _service(request, session).create_dataset(
        actor,
        CreateDatasetCommand(
            slug=payload.slug,
            name=payload.name,
            description=payload.description,
            dependency_id=payload.dependency_id,
            category_id=payload.category_id,
            visibility=payload.visibility,
            license=payload.license,
            tags=tuple(payload.tags),
            dcat=payload.dcat,
            style=payload.style,
        ),
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return DatasetCreateResponse(
        dataset=DatasetResponse.from_domain(dataset),
        draft_version=VersionResponse.from_domain(draft),
    )


@router.get(
    "/datasets/{dataset_id}",
    response_model=DatasetDetailResponse,
    summary="Detalle de dataset",
)
async def get_dataset(
    dataset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> DatasetDetailResponse:
    detail = await _service(request, session).get_dataset(actor, dataset_id)
    return _detail(detail)


@router.patch(
    "/datasets/{dataset_id}",
    response_model=DatasetResponse,
    summary="Editar metadatos del dataset",
)
async def update_dataset(
    dataset_id: UUID,
    payload: DatasetUpdateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> DatasetResponse:
    ip, user_agent = client_meta(request)
    dataset = await _service(request, session).update_dataset(
        actor,
        dataset_id,
        UpdateDatasetCommand(
            name=payload.name,
            description=payload.description,
            dependency_id=payload.dependency_id,
            category_id=payload.category_id,
            set_dependency="dependency_id" in payload.model_fields_set,
            set_category="category_id" in payload.model_fields_set,
            visibility=payload.visibility,
            license=payload.license,
            tags=tuple(payload.tags) if payload.tags is not None else None,
            dcat=payload.dcat,
            style=payload.style,
        ),
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return DatasetResponse.from_domain(dataset)


@router.delete("/datasets/{dataset_id}", response_model=DatasetResponse, summary="Archivar dataset")
async def archive_dataset(
    dataset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> DatasetResponse:
    ip, user_agent = client_meta(request)
    dataset = await _service(request, session).archive_dataset(
        actor,
        dataset_id,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return DatasetResponse.from_domain(dataset)


@router.get(
    "/datasets/{dataset_id}/versions",
    response_model=list[VersionSummary],
    summary="Historial de versiones",
)
async def list_versions(
    dataset_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> list[VersionSummary]:
    versions = await _service(request, session).list_versions(actor, dataset_id)
    return [VersionSummary.from_domain(item) for item in versions]


@router.post(
    "/datasets/{dataset_id}/versions",
    response_model=VersionResponse,
    status_code=201,
    summary="Crear borrador de versión",
)
async def create_version(
    dataset_id: UUID,
    request: Request,
    payload: VersionCreateRequest | None = None,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> VersionResponse:
    ip, user_agent = client_meta(request)
    command = CreateVersionCommand(base_version_id=payload.base_version_id if payload else None)
    version = await _service(request, session).create_draft(
        actor,
        dataset_id,
        command,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return VersionResponse.from_domain(version)


@router.delete(
    "/versions/{version_id}",
    response_model=VersionSummary,
    summary="Descartar versión en borrador",
)
async def discard_draft(
    version_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> VersionSummary:
    ip, user_agent = client_meta(request)
    version = await _service(request, session).discard_draft(
        actor,
        version_id,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    return VersionSummary.from_domain(version)


@router.get(
    "/versions/{version_id}",
    response_model=VersionDetailResponse,
    summary="Detalle de versión",
)
async def get_version(
    version_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> VersionDetailResponse:
    version = await _service(request, session).get_version(actor, version_id)
    fields = await _service(request, session).fields_for_version(actor, version.id)
    return VersionDetailResponse(
        version=VersionResponse.from_domain(version),
        fields=[FieldResponse.from_domain(field) for field in fields],
    )


@router.put(
    "/versions/{version_id}/schema",
    response_model=VersionDetailResponse,
    summary="Guardar esquema en borrador",
)
async def update_schema(
    version_id: UUID,
    payload: SchemaUpdateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> VersionDetailResponse:
    ip, user_agent = client_meta(request)
    version = await _service(request, session).update_schema(
        actor,
        version_id,
        payload.schema_,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    fields = await _service(request, session).fields_for_version(actor, version.id)
    return VersionDetailResponse(
        version=VersionResponse.from_domain(version),
        fields=[FieldResponse.from_domain(field) for field in fields],
    )


@router.post(
    "/versions/{version_id}/publish",
    response_model=DatasetDetailResponse,
    summary="Publicar versión",
)
async def publish_version(
    version_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> DatasetDetailResponse:
    ip, user_agent = client_meta(request)
    service = _service(request, session)
    version, _dataset = await service.publish_version(
        actor,
        version_id,
        request_id=get_request_id(),
        ip=ip,
        user_agent=user_agent,
    )
    detail = await service.get_dataset(actor, version.dataset_id)
    return _detail(detail)


@router.post(
    "/schema/validate",
    response_model=SchemaValidateResponse,
    summary="Validar esquema sin guardar",
)
async def validate_schema(
    payload: SchemaValidateRequest,
    request: Request,
    session: AsyncSession = Depends(get_tenant_session),
    actor: Actor = Depends(catalog_actor),
) -> SchemaValidateResponse:
    issues = await _service(request, session).validate_schema(
        actor,
        ValidateSchemaCommand(
            schema=payload.schema_,
            dataset_id=payload.dataset_id,
            base_version_id=payload.base_version_id,
        ),
    )
    return SchemaValidateResponse(
        valid=not issues,
        errors=[
            SchemaIssue(field=item.field, code=item.code, message=item.message) for item in issues
        ],
    )


@public_router.get("/datasets", summary="Catálogo público")
async def public_datasets(
    request: Request,
    q: str | None = Query(default=None, max_length=200),
    category_id: UUID | None = Query(default=None),
    tag: str | None = Query(default=None, max_length=60),
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> dict:
    items, total = await _service(request, session).public_list(
        tenant.id,
        PageParams(limit=limit, offset=offset, query=q),
        category_id=category_id,
        tag=tag,
    )
    return {"items": items, "total": total}


@public_router.get(
    "/{dataset_id}",
    response_model=PublicDatasetResponse,
    summary="Vista pública de un dataset",
)
async def public_dataset(
    dataset_id: UUID,
    request: Request,
    tenant: TenantContext = Depends(require_tenant),
    session: AsyncSession = Depends(get_platform_session),
) -> PublicDatasetResponse:
    payload = await _service(request, session).public_view(tenant.id, dataset_id)
    return PublicDatasetResponse.model_validate(payload, from_attributes=True)
