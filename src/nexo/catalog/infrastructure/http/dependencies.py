from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.domain.models import Actor
from nexo.bootstrap.container import get_container
from nexo.identity.domain.models import Principal
from nexo.identity.infrastructure.http.dependencies import (
    get_tenant_session,
    require_authenticated,
)


async def catalog_actor(
    request: Request,
    principal: Principal = Depends(require_authenticated),
    session: AsyncSession = Depends(get_tenant_session),
) -> Actor:
    actor = await get_container(request).authorization(session).actor_from_principal(principal)
    request.state.actor = actor
    request.state.principal = principal
    return actor
