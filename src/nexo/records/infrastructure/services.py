from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.audit.infrastructure.service import AuditService
from nexo.authorization.infrastructure.services import build_authorization_service
from nexo.bootstrap.settings import Settings
from nexo.catalog.infrastructure.repositories import (
    DatasetRepository,
    FieldRepository,
    VersionRepository,
)
from nexo.records.application.service import RecordService
from nexo.records.infrastructure.indexes import RecordIndexService
from nexo.records.infrastructure.repositories import RecordRepository, RevisionRepository
from nexo.shared.domain.clock import SystemClock


@dataclass
class RecordsServices:
    settings: Settings

    @classmethod
    def build(cls, settings: Settings) -> RecordsServices:
        return cls(settings=settings)

    def service(self, session: AsyncSession) -> RecordService:
        return RecordService(
            authz=build_authorization_service(session),
            datasets=DatasetRepository(session),
            versions=VersionRepository(session),
            fields=FieldRepository(session),
            records=RecordRepository(session),
            revisions=RevisionRepository(session),
            indexes=RecordIndexService(self.settings),
            audit=AuditService(session),
            clock=SystemClock(),
        )
