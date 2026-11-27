from __future__ import annotations

from uuid import uuid4

from httpx import AsyncClient

from nexo.identity.domain.models import Membership
from nexo.shared.infrastructure.db import Database
from tests.organization.helpers import create_member, mint_token, tenant_headers


async def admin_token(owner_db: Database, settings, tenant) -> tuple[str, Membership]:
    user, membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="admin@acme.example.org",
        role_key="org_admin",
        is_org_admin=True,
        full_name="Admin ACME",
    )
    token = await mint_token(
        owner_db, settings, tenant_id=tenant.id, user=user, membership=membership
    )
    return token, membership


async def test_viewer_and_editor_permissions(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    viewer, viewer_membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="viewer@acme.example.org",
        role_key="viewer",
    )
    viewer_token = await mint_token(
        owner_db, settings, tenant_id=tenant.id, user=viewer, membership=viewer_membership
    )
    headers = tenant_headers(viewer_token)

    dependencies = await api.get("/api/v1/organization/dependencies", headers=headers)
    assert dependencies.status_code == 200
    assert any(item["is_root"] for item in dependencies.json())

    denied = await api.post(
        "/api/v1/organization/dependencies",
        headers=headers,
        json={"slug": "nueva", "name": "Nueva"},
    )
    assert denied.status_code == 403

    editor, editor_membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="editor@acme.example.org",
        role_key="editor",
    )
    editor_token = await mint_token(
        owner_db, settings, tenant_id=tenant.id, user=editor, membership=editor_membership
    )
    editor_headers = tenant_headers(editor_token)
    roles = await api.get("/api/v1/organization/roles", headers=editor_headers)
    assert roles.status_code == 200
    assert {item["key"] for item in roles.json()} >= {
        "org_admin",
        "reviewer",
        "editor",
        "viewer",
    }
    assert (
        await api.post(
            "/api/v1/organization/roles",
            headers=editor_headers,
            json={"key": "custom", "name": "Custom"},
        )
    ).status_code == 403


async def test_admin_manages_dependency_tree(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _membership = await admin_token(owner_db, settings, tenant)
    headers = tenant_headers(token)

    parent = await api.post(
        "/api/v1/organization/dependencies",
        headers=headers,
        json={"slug": "direccion", "name": "Dirección"},
    )
    assert parent.status_code == 200
    parent_id = parent.json()["id"]
    child = await api.post(
        "/api/v1/organization/dependencies",
        headers=headers,
        json={"slug": "datos", "name": "Datos", "parent_id": parent_id},
    )
    assert child.status_code == 200
    child_id = child.json()["id"]

    cycle = await api.patch(
        f"/api/v1/organization/dependencies/{parent_id}",
        headers=headers,
        json={"parent_id": child_id},
    )
    assert cycle.status_code == 422

    blocked = await api.delete(f"/api/v1/organization/dependencies/{parent_id}", headers=headers)
    assert blocked.status_code == 409

    assert (
        await api.delete(f"/api/v1/organization/dependencies/{child_id}", headers=headers)
    ).status_code == 204
    assert (
        await api.delete(f"/api/v1/organization/dependencies/{parent_id}", headers=headers)
    ).status_code == 204


async def test_custom_role_matrix(api: AsyncClient, owner_db: Database, settings, tenant) -> None:
    token, _membership = await admin_token(owner_db, settings, tenant)
    headers = tenant_headers(token)

    created = await api.post(
        "/api/v1/organization/roles",
        headers=headers,
        json={
            "key": "analista",
            "name": "Analista",
            "permissions": ["dataset:read", "record:read"],
        },
    )
    assert created.status_code == 200
    role = created.json()
    assert role["permissions"] == ["dataset:read", "record:read"]

    updated = await api.put(
        f"/api/v1/organization/roles/{role['id']}/permissions",
        headers=headers,
        json={"permissions": ["dataset:read", "record:write"]},
    )
    assert updated.status_code == 200
    assert updated.json()["permissions"] == ["dataset:read", "record:write"]

    unknown = await api.put(
        f"/api/v1/organization/roles/{role['id']}/permissions",
        headers=headers,
        json={"permissions": ["inventado:leer"]},
    )
    assert unknown.status_code == 422

    system_roles = await api.get("/api/v1/organization/roles", headers=headers)
    system_id = next(item["id"] for item in system_roles.json() if item["key"] == "viewer")
    immutable = await api.put(
        f"/api/v1/organization/roles/{system_id}/permissions",
        headers=headers,
        json={"permissions": []},
    )
    assert immutable.status_code == 409

    permissions = await api.get("/api/v1/organization/permissions", headers=headers)
    assert permissions.status_code == 200
    assert len(permissions.json()) == 25


async def test_member_roles_and_last_admin_guard(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, membership = await admin_token(owner_db, settings, tenant)
    headers = tenant_headers(token)

    members = await api.get("/api/v1/organization/members", headers=headers)
    assert members.status_code == 200
    assert len(members.json()) == 1

    demote = await api.patch(
        f"/api/v1/organization/members/{membership.id}",
        headers=headers,
        json={"is_org_admin": False},
    )
    assert demote.status_code == 409

    second, _second_membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="admin2@acme.example.org",
        role_key="org_admin",
        is_org_admin=True,
    )
    promoted = await api.get("/api/v1/organization/members", headers=headers)
    assert len(promoted.json()) == 2
    assert any(item["email"] == second.email for item in promoted.json())

    demote_ok = await api.patch(
        f"/api/v1/organization/members/{membership.id}",
        headers=headers,
        json={"is_org_admin": False, "role_assignments": []},
    )
    assert demote_ok.status_code == 200
    assert demote_ok.json()["is_org_admin"] is False


async def test_admin_by_role_still_requires_totp(
    api: AsyncClient, owner_db: Database, tenant
) -> None:
    await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="roleadmin@acme.example.org",
        role_key="org_admin",
        is_org_admin=False,
    )
    login = await api.post(
        "/api/v1/auth/login",
        headers={"host": "acme.localhost"},
        json={"email": "roleadmin@acme.example.org", "password": "MemberPass123!"},
    )
    assert login.status_code == 202
    assert login.json()["totp_setup_required"] is True


async def test_invitation_assigns_default_viewer_role(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _membership = await admin_token(owner_db, settings, tenant)
    headers = {**tenant_headers(token), "X-CSRF-Token": "csrf-token"}
    api.cookies.set("nexo_csrf", "csrf-token")
    invited = await api.post(
        "/api/v1/auth/invitations",
        headers=headers,
        json={"email": "invitado@acme.example.org"},
    )
    assert invited.status_code == 200
    dev_token = invited.json()["dev_token"]

    accepted = await api.post(
        "/api/v1/auth/invitations/accept",
        headers={"host": "acme.localhost"},
        json={
            "token": dev_token,
            "full_name": "Invitado ACME",
            "password": "InvitadoPass123!",
        },
    )
    assert accepted.status_code == 200

    members = await api.get("/api/v1/organization/members", headers=tenant_headers(token))
    member = next(item for item in members.json() if item["email"] == "invitado@acme.example.org")
    assert [role["role_key"] for role in member["roles"]] == ["viewer"]


async def test_cross_tenant_token_is_rejected(
    api: AsyncClient, owner_db: Database, settings, tenant, provisioner
) -> None:
    token, _membership = await admin_token(owner_db, settings, tenant)
    await provisioner("beta", domain="beta.localhost")
    response = await api.get(
        "/api/v1/organization/dependencies",
        headers={"host": "beta.localhost", "Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401


async def test_acl_hides_dataset_from_unauthorized_viewer(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    viewer, membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="viewer3@acme.example.org",
        role_key="viewer",
    )
    token = await mint_token(
        owner_db, settings, tenant_id=tenant.id, user=viewer, membership=membership
    )
    response = await api.get(
        f"/api/v1/organization/datasets/{uuid4()}/acl",
        headers=tenant_headers(token),
    )
    assert response.status_code == 404


async def test_member_manager_cannot_grant_org_admin(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _membership = await admin_token(owner_db, settings, tenant)
    headers = tenant_headers(token)
    role = await api.post(
        "/api/v1/organization/roles",
        headers=headers,
        json={
            "key": "gestor_miembros",
            "name": "Gestor de miembros",
            "permissions": ["member:read", "member:manage"],
        },
    )
    assert role.status_code == 200
    supervisor, supervisor_membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="gestor@acme.example.org",
        role_key=None,
    )
    assigned = await api.patch(
        f"/api/v1/organization/members/{supervisor_membership.id}",
        headers=headers,
        json={"role_assignments": [{"role_id": role.json()["id"], "dependency_id": None}]},
    )
    assert assigned.status_code == 200

    supervisor_token = await mint_token(
        owner_db,
        settings,
        tenant_id=tenant.id,
        user=supervisor,
        membership=supervisor_membership,
    )
    escalation = await api.patch(
        f"/api/v1/organization/members/{supervisor_membership.id}",
        headers=tenant_headers(supervisor_token),
        json={"is_org_admin": True},
    )
    assert escalation.status_code == 403

    delete_role = await api.delete(
        f"/api/v1/organization/roles/{role.json()['id']}", headers=headers
    )
    assert delete_role.status_code == 409
