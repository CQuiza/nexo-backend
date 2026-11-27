from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Depends, Request, Response
from fastapi.security import APIKeyHeader
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from nexo.audit.infrastructure.service import AuditService
from nexo.bootstrap.container import get_container, get_platform_session
from nexo.identity.domain.models import ApiKey
from nexo.identity.domain.security import hash_token
from nexo.identity.infrastructure.repositories import ApiKeyRepository, ThrottleRepository
from nexo.shared.domain.errors import ForbiddenError, UnauthenticatedError
from nexo.tenancy.domain.tenant import TenantContext
from nexo.tenancy.infrastructure.http.dependencies import require_tenant
from nexo.tenancy.infrastructure.repositories import TenantRepository

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


@dataclass(frozen=True)
class ApiKeyPrincipal:
    key: ApiKey
    tenant: TenantContext
    scopes: frozenset[str]
    limit: int
    remaining: int
    reset_at: int


def _rate_headers(limit: int, remaining: int, reset_at: int) -> dict[str, str]:
    return {
        "X-RateLimit-Limit": str(limit),
        "X-RateLimit-Remaining": str(max(0, remaining)),
        "X-RateLimit-Reset": str(reset_at),
    }


async def authenticate_api_key(
    request: Request,
    response: Response,
    header: str | None = Depends(api_key_header),
    tenant: TenantContext = Depends(require_tenant),  # noqa: B008
    session: AsyncSession = Depends(get_platform_session),  # noqa: B008
) -> ApiKeyPrincipal:
    if not header:
        raise UnauthenticatedError("API key requerida.")
    key = await ApiKeyRepository(session).find_by_hash(hash_token(header))
    now = datetime.now(UTC)
    if (
        key is None
        or key.revoked_at is not None
        or (key.expires_at is not None and key.expires_at <= now)
        or key.tenant_id != tenant.id
    ):
        raise UnauthenticatedError("API key inválida.")

    current = await TenantRepository(session).get(tenant.id)
    tenant_limit = current.limits.max_api_rpm if current else 60
    redis_limiter = get_container(request).rate_limiter
    if redis_limiter is not None:
        key_result = await redis_limiter.check(
            f"api-key:{key.id}", key.rate_limit_per_min, 60
        )
        tenant_result = await redis_limiter.check(
            f"api-tenant:{tenant.id}", tenant_limit, 60
        )
        key_allowed = key_result.allowed
        tenant_allowed = tenant_result.allowed
        remaining = key_result.remaining
        reset_at = key_result.reset_at
    else:
        limiter = ThrottleRepository(session)
        key_allowed = await limiter.allow(f"api-key:{key.id}", key.rate_limit_per_min, 60)
        tenant_allowed = await limiter.allow(f"api-tenant:{tenant.id}", tenant_limit, 60)
        remaining = max(0, key.rate_limit_per_min - 1)
        reset_at = int((now + timedelta(seconds=60)).timestamp())
    if not key_allowed or not tenant_allowed:
        await AuditService(session).record(
            tenant_id=tenant.id,
            action="public_api.rate_limited",
            entity_type="api_key",
            actor_type="api_key",
            actor_id=key.id,
            actor_label=key.prefix,
            entity_id=str(key.id),
            after={"scope": key.scopes},
        )
        raise HTTPException(
            status_code=429,
            detail="Límite de solicitudes excedido.",
            headers={
                **_rate_headers(key.rate_limit_per_min, 0, reset_at),
                "Retry-After": "60",
            },
        )

    if redis_limiter is not None:
        quota_ok = await redis_limiter.consume_quota(
            f"quota:{key.id}:{now.date().isoformat()}",
            f"quota:{key.id}:{now.strftime('%Y-%m')}",
            daily_limit=key.daily_quota,
            monthly_limit=key.monthly_quota,
        )
    else:
        quota_ok = await ApiKeyRepository(session).consume(
            key,
            quota_date=now.date(),
            quota_month=now.strftime("%Y-%m"),
            now=now,
        )
    if not quota_ok:
        await AuditService(session).record(
            tenant_id=tenant.id,
            action="public_api.quota_exceeded",
            entity_type="api_key",
            actor_type="api_key",
            actor_id=key.id,
            actor_label=key.prefix,
            entity_id=str(key.id),
            after={"daily_quota": key.daily_quota, "monthly_quota": key.monthly_quota},
        )
        raise HTTPException(
            status_code=429,
            detail="Cuota de la API excedida.",
            headers={
                **_rate_headers(key.rate_limit_per_min, 0, reset_at),
                "Retry-After": "3600",
            },
        )

    for name, value in _rate_headers(key.rate_limit_per_min, remaining, reset_at).items():
        response.headers[name] = value
    request.state.api_key = key
    return ApiKeyPrincipal(
        key=key,
        tenant=tenant,
        scopes=frozenset(key.scopes),
        limit=key.rate_limit_per_min,
        remaining=remaining,
        reset_at=reset_at,
    )


def require_scope(scope: str) -> Callable[..., Any]:
    async def dependency(
        principal: ApiKeyPrincipal = Depends(authenticate_api_key),  # noqa: B008
    ) -> ApiKeyPrincipal:
        if scope not in principal.scopes:
            raise ForbiddenError("La API key no tiene el scope requerido.")
        return principal

    return dependency
