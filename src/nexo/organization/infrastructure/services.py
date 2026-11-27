from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.audit.infrastructure.service import AuditService
from nexo.authorization.infrastructure.services import build_authorization_service
from nexo.organization.application.service import OrganizationService
from nexo.organization.infrastructure.repositories import (
    AclRepository,
    DependencyRepository,
    MemberRepository,
    RoleRepository,
)


@dataclass
class OrganizationServices:
    @classmethod
    def build(cls) -> OrganizationServices:
        return cls()

    def service(self, session: AsyncSession) -> OrganizationService:
        return OrganizationService(
            authz=build_authorization_service(session),
            dependencies=DependencyRepository(session),
            roles=RoleRepository(session),
            members=MemberRepository(session),
            acl=AclRepository(session),
            audit=AuditService(session),
        )
