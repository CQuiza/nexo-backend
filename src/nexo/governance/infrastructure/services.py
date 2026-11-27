from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.audit.infrastructure.service import AuditService
from nexo.authorization.infrastructure.services import build_authorization_service
from nexo.bootstrap.settings import Settings
from nexo.catalog.infrastructure.repositories import (
    DatasetRepository,
    FieldRepository,
    VersionRepository,
)
from nexo.governance.application.service import GovernanceService
from nexo.governance.infrastructure.repositories import GovernanceRepository
from nexo.ingestion.infrastructure.repositories import ChangesetRepository
from nexo.records.infrastructure.repositories import RecordRepository, RevisionRepository
from nexo.shared.domain.clock import SystemClock
from nexo.shared.infrastructure.outbox import OutboxRepository
from nexo.shared.infrastructure.rate_limit import RedisCache


class GovernanceServices:
    def __init__(self, settings: Settings, cache: RedisCache | None = None) -> None:
        self.settings = settings
        self.cache = cache

    @classmethod
    def build(
        cls, settings: Settings, *, cache: RedisCache | None = None
    ) -> GovernanceServices:
        return cls(settings, cache)

    def service(self, session: AsyncSession) -> GovernanceService:
        return GovernanceService(
            authz=build_authorization_service(session),
            governance=GovernanceRepository(session),
            changesets=ChangesetRepository(session),
            datasets=DatasetRepository(session),
            versions=VersionRepository(session),
            fields=FieldRepository(session),
            records=RecordRepository(session),
            revisions=RevisionRepository(session),
            audit=AuditService(session),
            outbox=OutboxRepository(session),
            clock=SystemClock(),
            settings=self.settings,
            cache=self.cache,
        )
