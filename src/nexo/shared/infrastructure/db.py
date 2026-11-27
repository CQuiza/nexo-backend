from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from nexo.shared.application.context import RequestContext


class Base(DeclarativeBase):
    pass


class Database:
    def __init__(
        self,
        url: str,
        *,
        echo: bool = False,
        pool_size: int = 10,
        max_overflow: int = 20,
        pool_timeout: int = 30,
    ) -> None:
        kwargs: dict[str, object] = {
            "echo": echo,
            "pool_pre_ping": True,
        }
        if url.startswith("postgresql"):
            kwargs.update(
                pool_size=pool_size,
                max_overflow=max_overflow,
                pool_timeout=pool_timeout,
            )
        self.engine: AsyncEngine = create_async_engine(url, **kwargs)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def ping(self) -> None:
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def dispose(self) -> None:
        await self.engine.dispose()

    async def _apply_context(self, session: AsyncSession, context: RequestContext) -> None:
        settings = {
            "app.tenant_id": str(context.tenant_id) if context.tenant_id else "",
            "app.user_id": str(context.user_id) if context.user_id else "",
            "app.is_platform_admin": "true" if context.is_platform_admin else "false",
            "app.impersonation_id": (
                str(context.impersonation_id) if context.impersonation_id else ""
            ),
            "app.actor_label": context.actor_label or "",
        }
        for key, value in settings.items():
            await session.execute(
                text("SELECT set_config(:key, :value, true)"),
                {"key": key, "value": value},
            )

    @asynccontextmanager
    async def session(self, context: RequestContext | None = None) -> AsyncIterator[AsyncSession]:
        async with self.session_factory() as session, session.begin():
            await self._apply_context(session, context or RequestContext())
            yield session

    @asynccontextmanager
    async def session_for_tenant(
        self,
        tenant_id: UUID,
        *,
        user_id: UUID | None = None,
        actor_label: str | None = None,
    ) -> AsyncIterator[AsyncSession]:
        async with self.session(
            RequestContext(
                tenant_id=tenant_id,
                user_id=user_id,
                actor_label=actor_label,
            )
        ) as session:
            yield session
