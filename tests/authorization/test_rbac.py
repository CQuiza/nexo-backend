from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from nexo.authorization.domain.models import Actor, Resource
from nexo.authorization.domain.policy import can_approve_change
from nexo.authorization.infrastructure.services import build_authorization_service
from nexo.catalog.infrastructure.models import DatasetModel
from nexo.identity.domain.models import Principal
from nexo.organization.infrastructure.repositories import AclRepository
from nexo.shared.application.context import RequestContext
from nexo.shared.domain.ids import uuid7
from nexo.shared.infrastructure.db import Database
from nexo.tenancy.infrastructure.models import DependencyModel, RoleModel
from tests.organization.helpers import build_principal, create_member


async def _principal(
    owner_db: Database, tenant, email: str, role_key: str, *, dependency_id: UUID | None = None
) -> tuple[Principal, object]:
    user, membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email=email,
        role_key=role_key,
        dependency_id=dependency_id,
    )
    principal = build_principal(tenant_id=tenant.id, user=user, membership=membership)
    return principal, membership


async def _role_id(owner_db: Database, tenant_id: UUID, key: str) -> UUID:
    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        return (
            await session.execute(
                select(RoleModel.id).where(RoleModel.tenant_id == tenant_id, RoleModel.key == key)
            )
        ).scalar_one()


async def _dataset(owner_db: Database, tenant_id: UUID) -> UUID:
    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        row = DatasetModel(
            id=uuid7(),
            tenant_id=tenant_id,
            slug=f"ds-{uuid7().hex[:8]}",
            name="Dataset de prueba",
            description="",
            visibility="internal",
            status="active",
            license="",
        )
        session.add(row)
        await session.flush()
        return row.id


async def _dependency(owner_db: Database, tenant_id: UUID, slug: str) -> UUID:
    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        row = DependencyModel(
            id=uuid7(),
            tenant_id=tenant_id,
            slug=slug,
            name=slug.title(),
            parent_id=None,
            is_root=False,
            active=True,
        )
        session.add(row)
        await session.flush()
        return row.id


async def test_acl_can_restrict_and_extend(
    owner_db: Database, app_db: Database, provisioner
) -> None:
    tenant = await provisioner("acme", domain="acme.localhost")
    principal, _membership = await _principal(owner_db, tenant, "viewer@acme.example.org", "viewer")
    viewer_role_id = await _role_id(owner_db, tenant.id, "viewer")
    dataset_id = await _dataset(owner_db, tenant.id)

    async with app_db.session(
        RequestContext(tenant_id=tenant.id, user_id=principal.user.id)
    ) as session:
        service = build_authorization_service(session)
        actor = await service.actor_from_principal(principal)
        dataset = Resource(type="dataset", id=dataset_id)
        assert await service.can(actor, "dataset:read", dataset) is True
        assert await service.can(actor, "dataset:write", dataset) is False

        acl = AclRepository(session)
        await acl.upsert(
            tenant_id=tenant.id,
            dataset_id=dataset_id,
            principal_type="role",
            principal_id=viewer_role_id,
            can_read=False,
            can_write=False,
            can_approve=False,
            created_by=None,
        )

        restricted = build_authorization_service(session)
        restricted_actor = await restricted.actor_from_principal(principal)
        assert await restricted.can(restricted_actor, "dataset:read", dataset) is False

        await acl.upsert(
            tenant_id=tenant.id,
            dataset_id=dataset_id,
            principal_type="user",
            principal_id=principal.user.id,
            can_read=True,
            can_write=True,
            can_approve=False,
            created_by=None,
        )
        extended = build_authorization_service(session)
        extended_actor = await extended.actor_from_principal(principal)
        assert await extended.can(extended_actor, "dataset:write", dataset) is True
        assert await extended.can(extended_actor, "dataset:approve", dataset) is False
        assert (
            await extended.can(
                extended_actor, "acl:manage", Resource(type="dataset", id=dataset_id)
            )
            is False
        )


async def test_editor_is_scoped_to_dependency(
    owner_db: Database, app_db: Database, provisioner
) -> None:
    tenant = await provisioner("acme", domain="acme.localhost")
    dependency_a = await _dependency(owner_db, tenant.id, "a")
    dependency_b = await _dependency(owner_db, tenant.id, "b")
    principal, _membership = await _principal(
        owner_db,
        tenant,
        "editor@acme.example.org",
        "editor",
        dependency_id=dependency_a,
    )
    async with app_db.session(
        RequestContext(tenant_id=tenant.id, user_id=principal.user.id)
    ) as session:
        actor = await build_authorization_service(session).actor_from_principal(principal)
        assert actor.is_org_admin is False
        allowed = Resource(type="dataset", id=uuid4(), dependency_id=dependency_a)
        denied = Resource(type="dataset", id=uuid4(), dependency_id=dependency_b)
        assert await build_authorization_service(session).can(actor, "dataset:write", allowed)
        assert (
            await build_authorization_service(session).can(actor, "dataset:write", denied) is False
        )
        assert await build_authorization_service(session).can(actor, "dependency:manage") is False


async def test_org_admin_bypasses_without_assignments(provisioner, app_db: Database) -> None:
    tenant = await provisioner("acme", domain="acme.localhost")
    actor = Actor(
        user_id=uuid4(),
        tenant_id=tenant.id,
        membership_id=uuid4(),
        email="admin@acme.example.org",
        is_org_admin=True,
        role_keys=frozenset(),
        assignments=(),
    )
    async with app_db.session(RequestContext(tenant_id=tenant.id)) as session:
        service = build_authorization_service(session)
        assert await service.can(actor, "dataset:write", Resource(type="dataset", id=uuid4()))


def test_self_approval_is_forbidden() -> None:
    user_id = uuid4()
    assert can_approve_change(actor_user_id=user_id, author_user_id=uuid4()) is True
    assert can_approve_change(actor_user_id=user_id, author_user_id=user_id) is False


@pytest.mark.parametrize(
    ("permission", "expected"),
    [
        ("dependency:read", True),
        ("dependency:manage", False),
        ("dataset:read", True),
    ],
)
async def test_viewer_matrix(
    owner_db: Database,
    app_db: Database,
    provisioner,
    permission: str,
    expected: bool,
) -> None:
    tenant = await provisioner("acme", domain="acme.localhost")
    principal, _membership = await _principal(
        owner_db, tenant, "viewer2@acme.example.org", "viewer"
    )
    async with app_db.session(
        RequestContext(tenant_id=tenant.id, user_id=principal.user.id)
    ) as session:
        actor = await build_authorization_service(session).actor_from_principal(principal)
        assert await build_authorization_service(session).can(actor, permission) is expected
