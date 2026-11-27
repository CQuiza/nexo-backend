from __future__ import annotations

from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.bootstrap.settings import Settings
from nexo.identity.infrastructure.models import (
    MembershipModel,
    MembershipRoleModel,
    UserModel,
)
from nexo.ingestion.infrastructure.models import DatasetChangesetModel
from nexo.notifications.application.service import NotificationService
from nexo.notifications.infrastructure.repositories import (
    NotificationOutboxRepository,
)
from nexo.shared.infrastructure.models import OutboxEventModel
from nexo.tenancy.infrastructure.models import RoleModel


class NotificationDispatcher:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.outbox = NotificationOutboxRepository(session)

    async def process(self, service: NotificationService, *, limit: int = 50) -> int:
        events = await self.outbox.claim(
            limit=limit, now=__import__("datetime").datetime.now(__import__("datetime").UTC)
        )
        processed = 0
        for event in events:
            try:
                await self._handle(service, event)
            except Exception as exc:
                await self.outbox.failed(event, str(exc))
            else:
                await self.outbox.done(event)
                processed += 1
        return processed

    async def _handle(self, service: NotificationService, event: OutboxEventModel) -> None:
        if event.event_type == "notification.deliver":
            await service.deliver_email(event.tenant_id, event.payload)
            return
        changeset = await self._changeset(event)
        if event.event_type == "changeset.submitted" and changeset is not None:
            recipients = await self._recipients(
                event.tenant_id, ("reviewer",), exclude=changeset.created_by
            )
            title = "Changeset pendiente de revisión"
            body = f"Hay un changeset de {changeset.title or 'un dataset'} listo para revisar."
            await self._notify_many(
                service,
                event,
                recipients,
                "governance.submitted",
                title,
                body,
                f"/gestion/gobernanza/{changeset.id}",
            )
            return
        if (
            event.event_type in {"changeset.approved", "changeset.rejected"}
            and changeset is not None
        ):
            if changeset.created_by is None:
                return
            if event.event_type == "changeset.approved":
                title = "Changeset aprobado"
                body = "Tu changeset fue aprobado y está listo para publicar."
            else:
                title = "Changeset rechazado"
                body = f"Tu changeset fue rechazado: {event.payload.get('reason', '')}".strip()
            await self._notify_many(
                service,
                event,
                [changeset.created_by],
                "governance.approved"
                if event.event_type == "changeset.approved"
                else "governance.rejected",
                title,
                body,
                f"/gestion/gobernanza/{changeset.id}",
            )
            return
        if event.event_type == "dataset.published" and changeset is not None:
            if changeset.created_by is None:
                return
            await self._notify_many(
                service,
                event,
                [changeset.created_by],
                "governance.published",
                "Dataset publicado",
                "La publicación terminó correctamente.",
                f"/gestion/catalogo/{changeset.dataset_id}",
            )
            return
        if event.event_type == "analytics.export_ready":
            requested_by = event.payload.get("requested_by")
            if not requested_by:
                return
            await self._notify_many(
                service,
                event,
                [UUID(str(requested_by))],
                "export.ready",
                "Exportación lista",
                "Tu exportación está lista para descargar.",
                f"/gestion/indicadores/{event.payload.get('dashboard_id', '')}",
            )

    async def _changeset(self, event: OutboxEventModel) -> DatasetChangesetModel | None:
        value = event.payload.get("changeset_id")
        if not value:
            return None
        return await self.session.get(DatasetChangesetModel, UUID(str(value)))

    async def _recipients(
        self, tenant_id: UUID, roles: tuple[str, ...], *, exclude: UUID | None = None
    ) -> list[UUID]:
        stmt = (
            select(UserModel.id)
            .join(MembershipModel, MembershipModel.user_id == UserModel.id)
            .outerjoin(
                MembershipRoleModel,
                MembershipRoleModel.membership_id == MembershipModel.id,
            )
            .outerjoin(RoleModel, RoleModel.id == MembershipRoleModel.role_id)
            .where(
                MembershipModel.tenant_id == tenant_id,
                MembershipModel.status == "active",
                or_(MembershipModel.is_org_admin.is_(True), RoleModel.key.in_(roles)),
            )
            .distinct()
        )
        if exclude is not None:
            stmt = stmt.where(UserModel.id != exclude)
        return [row[0] for row in (await self.session.execute(stmt)).all()]

    async def _notify_many(
        self,
        service: NotificationService,
        event: OutboxEventModel,
        users: list[UUID],
        notification_type: str,
        title: str,
        body: str,
        href: str,
    ) -> None:
        for user_id in dict.fromkeys(users):
            await service.notify(
                tenant_id=event.tenant_id,
                user_id=user_id,
                notification_type=notification_type,
                title=title,
                body=body,
                payload={"href": href, "event": event.event_type},
                source_event_id=event.id,
            )
