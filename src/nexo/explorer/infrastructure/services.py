from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.infrastructure.services import build_authorization_service
from nexo.bootstrap.settings import Settings
from nexo.catalog.infrastructure.repositories import (
    DatasetRepository,
    FieldRepository,
    VersionRepository,
)
from nexo.explorer.application.service import ExplorerService
from nexo.records.infrastructure.repositories import RecordRepository
from nexo.shared.infrastructure.rate_limit import RedisCache


class ExplorerServices:
    def __init__(self, settings: Settings, cache: RedisCache | None = None) -> None:
        self.settings = settings
        self.cache = cache

    @classmethod
    def build(
        cls, settings: Settings, *, cache: RedisCache | None = None
    ) -> ExplorerServices:
        return cls(settings, cache)

    def service(self, session: AsyncSession) -> ExplorerService:
        return ExplorerService(
            session=session,
            authz=build_authorization_service(session),
            datasets=DatasetRepository(session),
            versions=VersionRepository(session),
            fields=FieldRepository(session),
            records=RecordRepository(session),
            settings=self.settings,
            cache=self.cache,
        )
