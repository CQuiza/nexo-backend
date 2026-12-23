from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.analytics.application.service import AnalyticsService
from nexo.analytics.infrastructure.repositories import AnalyticsRepository
from nexo.audit.infrastructure.service import AuditService
from nexo.authorization.infrastructure.services import build_authorization_service
from nexo.bootstrap.settings import Settings
from nexo.catalog.infrastructure.repositories import DatasetRepository, VersionRepository
from nexo.explorer.infrastructure.services import ExplorerServices
from nexo.shared.infrastructure.outbox import OutboxRepository
from nexo.shared.infrastructure.rate_limit import RedisCache
from nexo.shared.infrastructure.storage import build_storage


class AnalyticsServices:
    def __init__(
        self,
        settings: Settings,
        cache: RedisCache | None = None,
        explorer: ExplorerServices | None = None,
    ) -> None:
        self.settings = settings
        self.cache = cache
        self.explorer = explorer or ExplorerServices.build(settings, cache=cache)

    @classmethod
    def build(
        cls,
        settings: Settings,
        *,
        cache: RedisCache | None = None,
        explorer: ExplorerServices | None = None,
    ) -> AnalyticsServices:
        return cls(settings, cache, explorer)

    def service(self, session: AsyncSession) -> AnalyticsService:
        return AnalyticsService(
            session=session,
            authz=build_authorization_service(session),
            repository=AnalyticsRepository(session),
            datasets=DatasetRepository(session),
            versions=VersionRepository(session),
            audit=AuditService(session),
            storage=build_storage(self.settings),
            outbox=OutboxRepository(session),
            settings=self.settings,
            cache=self.cache,
            explorer=self.explorer.service(session),
        )
