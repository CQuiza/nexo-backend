from __future__ import annotations

from uuid import UUID

from nexo.shared.domain.errors import ForbiddenError


def can_approve_change(*, actor_user_id: UUID, author_user_id: UUID) -> bool:
    """Segregación de funciones: nadie aprueba su propio changeset."""
    return actor_user_id != author_user_id


def assert_can_approve_change(*, actor_user_id: UUID, author_user_id: UUID) -> None:
    if not can_approve_change(actor_user_id=actor_user_id, author_user_id=author_user_id):
        raise ForbiddenError("No puedes aprobar tu propio envío.")
