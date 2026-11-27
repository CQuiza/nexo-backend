from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class RequestContext:
    """Contexto de confianza que se fija en PostgreSQL para RLS."""

    tenant_id: UUID | None = None
    user_id: UUID | None = None
    is_platform_admin: bool = False
    actor_label: str | None = None
    impersonation_id: UUID | None = None
    request_id: str | None = None
