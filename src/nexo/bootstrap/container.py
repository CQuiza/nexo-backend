from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.analytics.infrastructure.services import AnalyticsServices
from nexo.authorization.application.service import AuthorizationService
from nexo.authorization.infrastructure.services import build_authorization_service
from nexo.bootstrap.logging import get_request_id
from nexo.bootstrap.settings import Settings
from nexo.catalog.infrastructure.services import CatalogServices
from nexo.connectors.infrastructure.services import ConnectorsServices
from nexo.explorer.infrastructure.services import ExplorerServices
from nexo.gis.infrastructure.services import GISServices
from nexo.governance.infrastructure.services import GovernanceServices
from nexo.identity.infrastructure.services import IdentityServices
from nexo.ingestion.infrastructure.services import IngestionServices
from nexo.notifications.infrastructure.services import NotificationServices
from nexo.organization.infrastructure.services import OrganizationServices
from nexo.records.infrastructure.services import RecordsServices
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from nexo.shared.infrastructure.health import HealthCheck, HealthChecker
from nexo.shared.infrastructure.rate_limit import RedisCache, RedisRateLimiter
from nexo.tenancy.infrastructure.services import TenancyServices


@dataclass
class Container:
    settings: Settings
    database: Database
    rate_limiter: RedisRateLimiter | None
    cache: RedisCache | None
    health: HealthCheck
    tenancy: TenancyServices
    identity: IdentityServices
    organization: OrganizationServices
    catalog: CatalogServices
    records: RecordsServices
    ingestion: IngestionServices
    connectors: ConnectorsServices
    governance: GovernanceServices
    gis: GISServices
    explorer: ExplorerServices
    analytics: AnalyticsServices
    notifications: NotificationServices

    @classmethod
    def build(cls, settings: Settings) -> Container:
        database = Database(
            settings.app_database_url or settings.database_url,
            echo=settings.debug,
            pool_size=settings.database_pool_size,
            max_overflow=settings.database_max_overflow,
            pool_timeout=settings.database_pool_timeout_seconds,
        )
        rate_limiter = (
            RedisRateLimiter(settings.redis_url, prefix=f"{settings.redis_prefix}:rl:")
            if settings.redis_url
            else None
        )
        cache = (
            RedisCache(settings.redis_url, prefix=f"{settings.redis_prefix}:cache:")
            if settings.redis_url
            else None
        )
        return cls(
            settings=settings,
            database=database,
            rate_limiter=rate_limiter,
            cache=cache,
            health=HealthChecker(database, settings, rate_limiter),
            tenancy=TenancyServices.build(database, settings),
            identity=IdentityServices.build(settings, rate_limiter=rate_limiter),
            organization=OrganizationServices.build(),
            catalog=CatalogServices.build(),
            records=RecordsServices.build(settings),
            ingestion=IngestionServices.build(settings),
            connectors=ConnectorsServices.build(settings),
            governance=GovernanceServices.build(settings, cache=cache),
            gis=GISServices.build(settings),
            explorer=ExplorerServices.build(settings, cache=cache),
            analytics=AnalyticsServices.build(settings, cache=cache),
            notifications=NotificationServices.build(settings),
        )

    def authorization(self, session: AsyncSession) -> AuthorizationService:
        return build_authorization_service(session)

    async def dispose(self) -> None:
        if self.rate_limiter is not None:
            await self.rate_limiter.close()
        if self.cache is not None:
            await self.cache.close()
        await self.database.dispose()


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    container = get_container(request)
    context = getattr(request.state, "context", None)
    if context is None:
        context = RequestContext(request_id=get_request_id())
    async with container.database.session(context) as session:
        yield session


async def get_platform_session(request: Request) -> AsyncIterator[AsyncSession]:
    container = get_container(request)
    context = RequestContext(
        is_platform_admin=True,
        actor_label="auth-service",
        request_id=get_request_id(),
    )
    async with container.database.session(context) as session:
        yield session
