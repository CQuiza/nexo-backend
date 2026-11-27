from __future__ import annotations

from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import select

from nexo.identity.infrastructure.email import EmailService
from nexo.ingestion.infrastructure.models import DatasetChangesetModel
from nexo.notifications.application.dispatch import NotificationDispatcher
from nexo.notifications.infrastructure.repositories import NotificationRepository
from nexo.notifications.infrastructure.services import NotificationServices
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.models import OutboxEventModel
from nexo.shared.infrastructure.outbox import OutboxRepository
from tests.organization.helpers import create_admin, create_member, tenant_headers
from tests.records.helpers import publish_dataset


async def test_notifications_inbox_preferences_and_outbox(
    api: AsyncClient, owner_db, settings, tenant, monkeypatch
) -> None:
    token, user, _membership = await create_admin(owner_db, settings, tenant)
    sent: list[str] = []

    async def fake_send(self, *, to: str, subject: str, body: str, tenant_name: str) -> None:
        sent.append(f"{tenant_name}|{to}|{subject}")

    monkeypatch.setattr(EmailService, "send_notification", fake_send)

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        services = NotificationServices.build(settings)
        service = services.service(session)
        row = await service.notify(
            tenant_id=tenant.id,
            user_id=user.id,
            notification_type="governance.approved",
            title="Changeset aprobado",
            body="Tu changeset está listo.",
            payload={"href": "/gestion/gobernanza/1"},
        )
        assert row is not None
        dispatched = await NotificationDispatcher(session, settings).process(service)
        assert dispatched == 1
        event = (
            await session.execute(
                select(OutboxEventModel).where(
                    OutboxEventModel.event_type == "notification.deliver"
                )
            )
        ).scalar_one()
        assert event.status == "done"
    assert sent and "ACME" in sent[0]

    headers = tenant_headers(token)
    inbox = await api.get("/api/v1/notifications", headers=headers)
    assert inbox.status_code == 200, inbox.text
    assert inbox.json()["unread"] == 1
    notification_id = inbox.json()["items"][0]["id"]
    assert inbox.json()["items"][0]["href"] == "/gestion/gobernanza/1"

    count = await api.get("/api/v1/notifications/unread-count", headers=headers)
    assert count.json()["unread"] == 1

    marked = await api.post(f"/api/v1/notifications/{notification_id}/read", headers=headers)
    assert marked.status_code == 200
    count = await api.get("/api/v1/notifications/unread-count", headers=headers)
    assert count.json()["unread"] == 0

    prefs = await api.get("/api/v1/notifications/preferences", headers=headers)
    assert prefs.status_code == 200
    assert any(item["type"] == "governance.approved" for item in prefs.json())
    updated = await api.put(
        "/api/v1/notifications/preferences",
        headers=headers,
        json={
            "items": [
                {
                    "type": "governance.approved",
                    "in_app": False,
                    "email": False,
                }
            ]
        },
    )
    assert updated.status_code == 200
    target = next(item for item in updated.json() if item["type"] == "governance.approved")
    assert target["in_app"] is False and target["email"] is False

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        services = NotificationServices.build(settings)
        service = services.service(session)
        await service.set_preference(
            tenant.id, user.id, "security.password_changed", in_app=False, email=False
        )
        critical = await service.set_preference(
            tenant.id, user.id, "security.password_changed", in_app=False, email=False
        )
        assert critical.critical is True and critical.in_app is True and critical.email is True
        source = uuid4()
        first = await service.notify(
            tenant_id=tenant.id,
            user_id=user.id,
            notification_type="governance.published",
            title="Duplicado",
            body="",
            source_event_id=source,
        )
        second = await service.notify(
            tenant_id=tenant.id,
            user_id=user.id,
            notification_type="governance.published",
            title="Duplicado",
            body="",
            source_event_id=source,
        )
        assert first is not None and second is None

    # Un fallo de correo deja el evento reintentable y no borra la notificación.
    async def failing_send(self, *, to: str, subject: str, body: str, tenant_name: str) -> None:
        raise RuntimeError("smtp caído")

    monkeypatch.setattr(EmailService, "send_notification", failing_send)
    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        services = NotificationServices.build(settings)
        service = services.service(session)
        await service.notify(
            tenant_id=tenant.id,
            user_id=user.id,
            notification_type="governance.published",
            title="Correo que falla",
            body="",
        )
        await NotificationDispatcher(session, settings).process(service)
        event = (
            await session.execute(
                select(OutboxEventModel)
                .where(OutboxEventModel.event_type == "notification.deliver")
                .order_by(OutboxEventModel.created_at.desc())
                .limit(1)
            )
        ).scalar_one()
        assert event.status in {"pending", "failed"}
        assert event.attempts == 1
        rows = await NotificationRepository(session).list(tenant.id, user.id, limit=20, offset=0)
        assert any(item.title == "Correo que falla" for item in rows[0])


async def test_governance_events_notify_author_and_reviewer(
    api: AsyncClient, owner_db, settings, tenant
) -> None:
    _token, author, _membership = await create_admin(owner_db, settings, tenant)
    reviewer, _reviewer_membership = await create_member(
        owner_db,
        tenant_id=tenant.id,
        email="reviewer.notify@acme.example.org",
        role_key="reviewer",
    )
    dataset = await publish_dataset(api, _token, slug="notificaciones")

    async with owner_db.session(RequestContext(is_platform_admin=True)) as session:
        changeset = DatasetChangesetModel(
            id=__import__("uuid").uuid4(),
            tenant_id=tenant.id,
            dataset_id=__import__("uuid").UUID(dataset["id"]),
            status="submitted",
            source="ingestion",
            title="Cambio de prueba",
            summary="Resumen",
            created_by=author.id,
        )
        session.add(changeset)
        await session.flush()
        outbox = OutboxRepository(session)
        await outbox.append(
            tenant.id,
            "changeset.submitted",
            {"changeset_id": str(changeset.id), "dataset_id": dataset["id"]},
        )
        services = NotificationServices.build(settings)
        service = services.service(session)
        await NotificationDispatcher(session, settings).process(service)
        reviewer_rows, _total, _unread = await NotificationRepository(session).list(
            tenant.id, reviewer.id, limit=10, offset=0
        )
        assert any(row.type == "governance.submitted" for row in reviewer_rows)

        changeset.status = "approved"
        await session.flush()
        await outbox.append(
            tenant.id,
            "changeset.approved",
            {"changeset_id": str(changeset.id), "dataset_id": dataset["id"]},
        )
        await NotificationDispatcher(session, settings).process(service)
        author_rows, _total, _unread = await NotificationRepository(session).list(
            tenant.id, author.id, limit=10, offset=0
        )
        assert any(row.type == "governance.approved" for row in author_rows)
