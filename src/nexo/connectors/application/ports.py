from __future__ import annotations

from typing import Any, Protocol
from uuid import UUID


class AuditPort(Protocol):
    async def record(
        self,
        *,
        tenant_id: UUID | None,
        action: str,
        entity_type: str,
        actor_type: str = "system",
        actor_id: UUID | None = None,
        actor_label: str | None = None,
        entity_id: str | None = None,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        request_id: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> None: ...
