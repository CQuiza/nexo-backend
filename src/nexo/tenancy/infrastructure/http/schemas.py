from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from nexo.tenancy.domain.tenant import (
    Tenant,
    TenantBranding,
    TenantLimits,
    TenantStatus,
)


class TenantLimitsSchema(BaseModel):
    max_datasets: int = 50
    max_records: int = 2_000_000
    max_storage_bytes: int = 50 * 1024**3
    max_users: int = 500
    max_api_rpm: int = 300
    max_upload_bytes: int = 500 * 1024**2

    @classmethod
    def from_domain(cls, limits: TenantLimits) -> TenantLimitsSchema:
        return cls(**limits.to_dict())


class TenantBrandingSchema(BaseModel):
    name: str
    logo_url: str | None = None
    primary_color: str = "#0b1f3a"
    accent_color: str = "#1f8a70"
    favicon_url: str | None = None

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None, *, fallback_name: str) -> TenantBrandingSchema:
        branding = TenantBranding.from_dict(value, fallback_name=fallback_name)
        return cls(**branding.to_dict())


class TenantCreateRequest(BaseModel):
    slug: str = Field(
        min_length=3, max_length=63, pattern=r"^[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])?$"
    )
    name: str = Field(min_length=2, max_length=200)
    primary_domain: str | None = Field(default=None, max_length=253)
    limits: TenantLimitsSchema | None = None
    branding: TenantBrandingSchema | None = None


class TenantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    slug: str
    name: str
    status: TenantStatus
    primary_domain: str | None = None
    limits: TenantLimitsSchema
    branding: TenantBrandingSchema
    created_at: datetime
    updated_at: datetime | None = None
    archived_at: datetime | None = None

    @classmethod
    def from_domain(cls, tenant: Tenant, primary_domain: str | None = None) -> TenantResponse:
        return cls(
            id=tenant.id,
            slug=tenant.slug,
            name=tenant.name,
            status=tenant.status,
            primary_domain=primary_domain,
            limits=TenantLimitsSchema.from_domain(tenant.limits),
            branding=TenantBrandingSchema.model_validate(tenant.branding.to_dict()),
            created_at=tenant.created_at,
            updated_at=tenant.updated_at,
            archived_at=tenant.archived_at,
        )


class TenantListResponse(BaseModel):
    items: list[TenantResponse]
    total: int
    limit: int
    offset: int


class TenantStatusRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class TenantLegalSchema(BaseModel):
    privacy: str = Field(default="", max_length=8000)
    terms: str = Field(default="", max_length=8000)
    contact: str = Field(default="", max_length=500)


class TenantSettingsUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    slug: str | None = Field(
        default=None,
        min_length=3,
        max_length=63,
        pattern=r"^[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])?$",
    )
    primary_domain: str | None = Field(default=None, max_length=253)
    timezone: str | None = Field(default=None, max_length=80)
    default_license: str | None = Field(default=None, max_length=200)
    legal: TenantLegalSchema | None = None
    api_cors_origins: list[str] | None = None
    branding: TenantBrandingSchema | None = None


class TenantLimitsUpdateRequest(BaseModel):
    max_datasets: int | None = Field(default=None, ge=1)
    max_records: int | None = Field(default=None, ge=0)
    max_storage_bytes: int | None = Field(default=None, ge=0)
    max_users: int | None = Field(default=None, ge=1)
    max_api_rpm: int | None = Field(default=None, ge=1)
    max_upload_bytes: int | None = Field(default=None, ge=1)

    def merged(self, current: TenantLimits) -> dict[str, int]:
        data = current.to_dict()
        data.update({key: value for key, value in self.model_dump().items() if value is not None})
        return data


class ImpersonationRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
    ttl_minutes: int | None = Field(default=None, ge=1, le=240)


class ImpersonationResponse(BaseModel):
    token: str
    expires_at: datetime
    tenant: TenantResponse


class UsageResponse(BaseModel):
    limits: TenantLimitsSchema
    usage: dict[str, int]


class TenantContextResponse(BaseModel):
    id: UUID
    slug: str
    name: str
    status: TenantStatus
    branding: TenantBrandingSchema
    limits: TenantLimitsSchema
    impersonated_by: str | None = None
