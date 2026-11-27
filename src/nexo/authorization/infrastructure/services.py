from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from nexo.authorization.application.service import AuthorizationService
from nexo.authorization.infrastructure.repositories import (
    DatasetAclRepository,
    PermissionCatalogRepository,
    RoleAssignmentRepository,
)


def build_authorization_service(session: AsyncSession) -> AuthorizationService:
    return AuthorizationService(
        assignments=RoleAssignmentRepository(session),
        catalog=PermissionCatalogRepository(session),
        acl=DatasetAclRepository(session),
    )
