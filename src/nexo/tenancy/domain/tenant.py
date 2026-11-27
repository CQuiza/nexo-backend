from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from nexo.shared.domain.entities import Entity, ValueObject
from nexo.shared.domain.ids import uuid7


class TenantStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    ARCHIVED = "archived"


DEFAULT_LIMITS: dict[str, int] = {
    "max_datasets": 50,
    "max_records": 2_000_000,
    "max_storage_bytes": 50 * 1024**3,
    "max_users": 500,
    "max_api_rpm": 300,
    "max_upload_bytes": 500 * 1024**2,
}


@dataclass(frozen=True)
class TenantLimits(ValueObject):
    max_datasets: int = 50
    max_records: int = 2_000_000
    max_storage_bytes: int = 50 * 1024**3
    max_users: int = 500
    max_api_rpm: int = 300
    max_upload_bytes: int = 500 * 1024**2

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> TenantLimits:
        data = {**DEFAULT_LIMITS, **(value or {})}
        return cls(
            max_datasets=int(data["max_datasets"]),
            max_records=int(data["max_records"]),
            max_storage_bytes=int(data["max_storage_bytes"]),
            max_users=int(data["max_users"]),
            max_api_rpm=int(data["max_api_rpm"]),
            max_upload_bytes=int(data["max_upload_bytes"]),
        )

    def to_dict(self) -> dict[str, int]:
        return {
            "max_datasets": self.max_datasets,
            "max_records": self.max_records,
            "max_storage_bytes": self.max_storage_bytes,
            "max_users": self.max_users,
            "max_api_rpm": self.max_api_rpm,
            "max_upload_bytes": self.max_upload_bytes,
        }


@dataclass(frozen=True)
class TenantBranding(ValueObject):
    name: str
    logo_url: str | None = None
    primary_color: str = "#0b1f3a"
    accent_color: str = "#1f8a70"
    favicon_url: str | None = None

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None, *, fallback_name: str) -> TenantBranding:
        data = value or {}
        return cls(
            name=str(data.get("name") or fallback_name),
            logo_url=data.get("logo_url"),
            primary_color=str(data.get("primary_color") or "#0b1f3a"),
            accent_color=str(data.get("accent_color") or "#1f8a70"),
            favicon_url=data.get("favicon_url"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "logo_url": self.logo_url,
            "primary_color": self.primary_color,
            "accent_color": self.accent_color,
            "favicon_url": self.favicon_url,
        }


@dataclass(kw_only=True)
class Tenant(Entity):
    slug: str
    name: str
    status: TenantStatus
    settings: dict[str, Any] = field(default_factory=dict)
    branding: TenantBranding = field(default_factory=lambda: TenantBranding(name="NEXO"))
    limits: TenantLimits = field(default_factory=TenantLimits)
    archived_at: datetime | None = None

    @classmethod
    def create(
        cls,
        *,
        slug: str,
        name: str,
        limits: TenantLimits | None = None,
        branding: TenantBranding | None = None,
        settings: dict[str, Any] | None = None,
    ) -> Tenant:
        return cls(
            id=uuid7(),
            slug=slug,
            name=name,
            status=TenantStatus.ACTIVE,
            settings=settings or {},
            branding=branding or TenantBranding(name=name),
            limits=limits or TenantLimits(),
        )


@dataclass(kw_only=True)
class TenantDomain(Entity):
    tenant_id: UUID
    domain: str
    is_primary: bool = False
    verified_at: datetime | None = None

    @classmethod
    def create(
        cls,
        *,
        tenant_id: UUID,
        domain: str,
        is_primary: bool = True,
    ) -> TenantDomain:
        return cls(id=uuid7(), tenant_id=tenant_id, domain=domain, is_primary=is_primary)


@dataclass(kw_only=True)
class Dependency(Entity):
    tenant_id: UUID
    slug: str
    name: str
    parent_id: UUID | None = None
    is_root: bool = False
    active: bool = True

    @classmethod
    def create(
        cls,
        *,
        tenant_id: UUID,
        slug: str,
        name: str,
        parent_id: UUID | None = None,
        is_root: bool = False,
    ) -> Dependency:
        return cls(
            id=uuid7(),
            tenant_id=tenant_id,
            slug=slug,
            name=name,
            parent_id=parent_id,
            is_root=is_root,
        )


@dataclass(kw_only=True)
class Role(Entity):
    tenant_id: UUID
    key: str
    name: str
    description: str = ""
    is_system: bool = False

    @classmethod
    def create(
        cls,
        *,
        tenant_id: UUID,
        key: str,
        name: str,
        description: str = "",
        is_system: bool = False,
    ) -> Role:
        return cls(
            id=uuid7(),
            tenant_id=tenant_id,
            key=key,
            name=name,
            description=description,
            is_system=is_system,
        )


@dataclass(frozen=True)
class TenantContext:
    id: UUID
    slug: str
    name: str
    status: TenantStatus
    branding: dict[str, Any]
    limits: dict[str, Any]
    settings: dict[str, Any] = field(default_factory=dict)
    impersonation_id: UUID | None = None
    impersonated_by: str | None = None


@dataclass(frozen=True)
class PlatformActor:
    label: str


@dataclass(frozen=True)
class TenantUsage:
    datasets: int = 0
    records: int = 0
    storage_bytes: int = 0
    users: int = 0
    api_rpm: int = 0
