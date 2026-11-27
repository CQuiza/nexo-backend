from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.audit.infrastructure.service import AuditService
from nexo.authorization.infrastructure.services import build_authorization_service
from nexo.bootstrap.settings import Settings
from nexo.catalog.infrastructure.repositories import DatasetRepository, VersionRepository
from nexo.connectors.application.service import ConnectorService
from nexo.connectors.infrastructure.repositories import (
    ConnectorRepository,
    ConnectorRunRepository,
)
from nexo.ingestion.infrastructure.repositories import ChangesetRepository
from nexo.records.infrastructure.repositories import RecordRepository
from nexo.shared.domain.clock import SystemClock


@dataclass
class ConnectorsServices:
    settings: Settings

    @classmethod
    def build(cls, settings: Settings) -> ConnectorsServices:
        return cls(settings=settings)

    def service(self, session: AsyncSession) -> ConnectorService:
        return ConnectorService(
            authz=build_authorization_service(session),
            connectors=ConnectorRepository(session),
            runs=ConnectorRunRepository(session),
            datasets=DatasetRepository(session),
            versions=VersionRepository(session),
            changesets=ChangesetRepository(session),
            records=RecordRepository(session),
            audit=AuditService(session),
            clock=SystemClock(),
            settings=self.settings,
        )
