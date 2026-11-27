from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from nexo.shared.domain.errors import PayloadTooLargeError, QuotaExceededError
from nexo.tenancy.domain.tenant import TenantLimits, TenantUsage

LIMIT_BY_RESOURCE = {
    "datasets": ("max_datasets", False),
    "records": ("max_records", False),
    "storage_bytes": ("max_storage_bytes", False),
    "users": ("max_users", False),
    "api_rpm": ("max_api_rpm", False),
    "upload_bytes": ("max_upload_bytes", True),
}

USAGE_BY_RESOURCE = {
    "datasets": "datasets",
    "records": "records",
    "storage_bytes": "storage_bytes",
    "users": "users",
    "api_rpm": "api_rpm",
}


@dataclass(frozen=True)
class QuotaDecision:
    resource: str
    allowed: bool
    limit: int
    used: int
    requested: int


class QuotaService:
    def check(
        self,
        limits: TenantLimits,
        usage: TenantUsage,
        resource: str,
        requested: int = 0,
        *,
        tenant_id: UUID | None = None,
    ) -> QuotaDecision:
        if resource not in LIMIT_BY_RESOURCE:
            raise ValueError(f"Recurso de cuota desconocido: {resource}")
        limit_attr, is_per_item = LIMIT_BY_RESOURCE[resource]
        limit = int(getattr(limits, limit_attr))
        used = 0 if is_per_item else int(getattr(usage, USAGE_BY_RESOURCE[resource]))
        allowed = requested <= limit if is_per_item else used + requested <= limit
        decision = QuotaDecision(
            resource=resource,
            allowed=allowed,
            limit=limit,
            used=used,
            requested=requested,
        )
        if not allowed:
            error_cls = PayloadTooLargeError if resource == "upload_bytes" else QuotaExceededError
            raise error_cls(
                f"La cuota de {resource} fue excedida.",
                errors=[
                    {
                        "field": resource,
                        "code": "quota-exceeded",
                        "message": f"límite={limit}, usado={used}, solicitado={requested}",
                    }
                ],
            )
        return decision
