from __future__ import annotations

from httpx import AsyncClient
from sqlalchemy import text

from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from tests.organization.helpers import create_admin, tenant_headers
from tests.records.helpers import create_record, publish_dataset


async def test_rebuild_indexes_creates_and_reuses(
    api: AsyncClient, owner_db: Database, settings, tenant
) -> None:
    token, _user, _membership = await create_admin(owner_db, settings, tenant)
    dataset = await publish_dataset(api, token, slug="indexado")
    await create_record(api, token, dataset["id"], codigo="IDX-1", habitantes=10)
    headers = tenant_headers(token)

    first = await api.post(
        f"/api/v1/catalog/datasets/{dataset['id']}/indexes/rebuild", headers=headers
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["failed"] == 0
    assert body["created"] > 0

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        definitions = dict(
            (
                await session.execute(
                    text(
                        "SELECT indexname, indexdef FROM pg_indexes "
                        "WHERE schemaname='public' AND indexname LIKE :prefix"
                    ),
                    {"prefix": f"ix_rec_{dataset['id'].replace('-', '')[:10]}_%"},
                )
            ).all()
        )
        assert definitions
        assert any("habitantes" in name for name in definitions)
        assert any(
            "habitantes" in name and "updated_at" in definition
            for name, definition in definitions.items()
        )
        await session.execute(text("SET LOCAL enable_seqscan = off"))
        plan = (
            (
                await session.execute(
                    text(
                        "EXPLAIN SELECT id FROM public.records "
                        "WHERE dataset_id = :dataset_id "
                        "AND ((attributes->>'habitantes')::integer) >= 10 "
                        "AND is_deleted = false"
                    ),
                    {"dataset_id": dataset["id"]},
                )
            )
            .scalars()
            .all()
        )
        plan_text = "\n".join(plan)
        assert "Seq Scan" not in plan_text
        assert "Index" in plan_text

    second = await api.post(
        f"/api/v1/catalog/datasets/{dataset['id']}/indexes/rebuild", headers=headers
    )
    assert second.status_code == 200
    assert second.json()["failed"] == 0
