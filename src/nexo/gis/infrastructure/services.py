from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.infrastructure.services import build_authorization_service
from nexo.bootstrap.settings import Settings
from nexo.catalog.infrastructure.repositories import (
    DatasetRepository,
    FieldRepository,
    VersionRepository,
)
from nexo.gis.infrastructure.service import GISService
from nexo.records.infrastructure.repositories import RecordRepository


class GISServices:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @classmethod
    def build(cls, settings: Settings) -> GISServices:
        return cls(settings)

    def service(self, session: AsyncSession) -> GISService:
        return GISService(
            session=session,
            authz=build_authorization_service(session),
            datasets=DatasetRepository(session),
            versions=VersionRepository(session),
            fields=FieldRepository(session),
            records=RecordRepository(session),
            settings=self.settings,
        )
