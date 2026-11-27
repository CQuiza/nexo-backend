from __future__ import annotations

from collections.abc import Awaitable, Callable
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.domain.models import Actor, Resource
from nexo.bootstrap.container import get_container
from nexo.identity.domain.models import Principal
from nexo.identity.infrastructure.http.dependencies import (
    get_tenant_session,
    require_authenticated,
)
from nexo.shared.domain.errors import ForbiddenError, NotFoundError, ValidationError

ResourceResolver = Callable[[Request, AsyncSession], Awaitable[Resource | None]]


def require_permission(
    permission: str,
    resolver: ResourceResolver | None = None,
    *,
    not_found: bool = False,
) -> Callable[..., Awaitable[Principal]]:
    """Dependencia que exige un permiso y deja el actor en ``request.state``.

    ``not_found`` convierte la denegación en 404 cuando revelar la existencia
    del recurso filtraría información (por ejemplo, datasets de otro ámbito).
    """

    async def guard(
        request: Request,
        principal: Principal = Depends(require_authenticated),
        session: AsyncSession = Depends(get_tenant_session),
    ) -> Principal:
        service = get_container(request).authorization(session)
        actor = await service.actor_from_principal(principal)
        resource = await resolver(request, session) if resolver is not None else None
        if not await service.can(actor, permission, resource):
            if not_found:
                raise NotFoundError("Recurso no encontrado.")
            raise ForbiddenError("No tienes permiso para esta acción.")
        request.state.actor = actor
        request.state.principal = principal
        return principal

    return guard


async def dataset_resource(request: Request, session: AsyncSession) -> Resource:
    raw = request.path_params.get("dataset_id")
    try:
        dataset_id = UUID(str(raw))
    except (ValueError, TypeError) as exc:
        raise ValidationError("Identificador de dataset inválido.") from exc
    return Resource(type="dataset", id=dataset_id)


def current_actor(request: Request) -> Actor:
    actor: Actor | None = getattr(request.state, "actor", None)
    if actor is None:
        raise ForbiddenError("No hay actor autorizado en el request.")
    return actor
