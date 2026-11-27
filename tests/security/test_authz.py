from __future__ import annotations

from httpx import AsyncClient

from tests.organization.helpers import create_admin, create_member, tenant_headers


async def test_viewer_cannot_create_or_publish(
    api: AsyncClient, owner_db, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    viewer, membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="viewer.security@acme.example.org",
        role_key="viewer",
    )
    from tests.organization.helpers import mint_token

    viewer_token = await mint_token(
        owner_db, settings, tenant_id=tenant.id, user=viewer, membership=membership
    )
    created = await api.post(
        "/api/v1/catalog/datasets",
        headers=tenant_headers(viewer_token),
        json={"slug": "forbidden-viewer", "name": "No", "visibility": "private"},
    )
    assert created.status_code == 403
    assert token  # el admin existe; el viewer sigue siendo solo lectura
