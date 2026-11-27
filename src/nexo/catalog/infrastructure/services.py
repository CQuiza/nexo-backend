from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.audit.infrastructure.service import AuditService
from nexo.authorization.infrastructure.services import build_authorization_service
from nexo.catalog.application.service import CatalogService
from nexo.catalog.infrastructure.repositories import (
    CategoryRepository,
    DatasetRepository,
    FieldIndexRepository,
    FieldRepository,
    VersionRepository,
)
from nexo.shared.domain.clock import SystemClock


@dataclass
class CatalogServices:
    @classmethod
    def build(cls) -> CatalogServices:
        return cls()

    def service(self, session: AsyncSession) -> CatalogService:
        return CatalogService(
            authz=build_authorization_service(session),
            categories=CategoryRepository(session),
            datasets=DatasetRepository(session),
            versions=VersionRepository(session),
            fields=FieldRepository(session),
            indexes=FieldIndexRepository(session),
            audit=AuditService(session),
            clock=SystemClock(),
        )
