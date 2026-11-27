from __future__ import annotations

from typing import Any, cast
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.shared.infrastructure.db import Base


class SqlAlchemyRepository[ModelT: Base]:
    model: type[ModelT]

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, entity_id: UUID) -> ModelT | None:
        return await self.session.get(self.model, entity_id)

    async def add(self, model: ModelT) -> ModelT:
        self.session.add(model)
        await self.session.flush()
        return model

    async def delete(self, model: ModelT) -> None:
        await self.session.delete(model)
        await self.session.flush()


class TenantScopedRepository[ModelT: Base](SqlAlchemyRepository[ModelT]):
    def __init__(self, session: AsyncSession, tenant_id: UUID) -> None:
        super().__init__(session)
        self.tenant_id = tenant_id

    def query(self) -> Select[Any]:
        tenant_column = cast(Any, self.model).tenant_id
        return select(self.model).where(tenant_column == self.tenant_id)
