from __future__ import annotations

from dataclasses import dataclass

from nexo.bootstrap.settings import Settings
from nexo.shared.domain.clock import Clock, SystemClock
from nexo.shared.infrastructure.db import Database
from nexo.tenancy.application.quotas import QuotaService
from nexo.tenancy.infrastructure.resolver import TenantResolver


@dataclass
class TenancyServices:
    settings: Settings
    resolver: TenantResolver
    quotas: QuotaService
    clock: Clock

    @classmethod
    def build(cls, database: Database, settings: Settings) -> TenancyServices:
        return cls(
            settings=settings,
            resolver=TenantResolver(database, settings),
            quotas=QuotaService(),
            clock=SystemClock(),
        )
