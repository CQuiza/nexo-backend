from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.audit.infrastructure.service import AuditService
from nexo.authorization.infrastructure.services import build_authorization_service
from nexo.bootstrap.settings import Settings
from nexo.catalog.infrastructure.repositories import DatasetRepository, VersionRepository
from nexo.ingestion.application.service import IngestionService
from nexo.ingestion.infrastructure.repositories import ChangesetRepository, JobRepository
from nexo.records.infrastructure.repositories import RecordRepository
from nexo.shared.domain.clock import SystemClock
from nexo.shared.infrastructure.storage import ObjectStorage, build_storage


@dataclass
class IngestionServices:
    settings: Settings
    storage: ObjectStorage

    @classmethod
    def build(cls, settings: Settings) -> IngestionServices:
        return cls(settings=settings, storage=build_storage(settings))

    def service(self, session: AsyncSession) -> IngestionService:
        return IngestionService(
            authz=build_authorization_service(session),
            jobs=JobRepository(session),
            changesets=ChangesetRepository(session),
            datasets=DatasetRepository(session),
            versions=VersionRepository(session),
            records=RecordRepository(session),
            storage=self.storage,
            audit=AuditService(session),
            clock=SystemClock(),
            settings=self.settings,
        )
