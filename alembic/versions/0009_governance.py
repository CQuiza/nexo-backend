"""governance workflow, review comments and publication

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-20

"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

from nexo.authorization.domain.catalog import (
    GOVERNANCE_APPROVE,
    GOVERNANCE_READ,
    GOVERNANCE_SUBMIT,
)

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = (
    "draft",
    "submitted",
    "in_review",
    "approved",
    "rejected",
    "applied",
    "stale",
    "cancelled",
    "failed",
    "published",
    "rolled_back",
)


def upgrade() -> None:
    op.execute("SELECT set_config('app.is_platform_admin', 'true', true)")
    op.drop_constraint("ck_dataset_changesets_status", "dataset_changesets", type_="check")
    op.add_column("dataset_changesets", sa.Column("schema", JSONB()))
    op.add_column("dataset_changesets", sa.Column("submitted_at", sa.DateTime(timezone=True)))
    op.add_column("dataset_changesets", sa.Column("submitted_by", UUID(as_uuid=True)))
    op.add_column("dataset_changesets", sa.Column("reviewed_at", sa.DateTime(timezone=True)))
    op.add_column("dataset_changesets", sa.Column("reviewed_by", UUID(as_uuid=True)))
    op.add_column("dataset_changesets", sa.Column("rejection_reason", sa.Text()))
    op.add_column("dataset_changesets", sa.Column("published_version_id", UUID(as_uuid=True)))
    status_list = ", ".join(f"'{status}'" for status in STATUSES)
    op.create_check_constraint(
        "ck_dataset_changesets_status",
        "dataset_changesets",
        f"status IN ({status_list})",
    )
    op.add_column("changeset_rows", sa.Column("record_id", UUID(as_uuid=True)))

    op.create_table(
        "changeset_comments",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "changeset_id",
            UUID(as_uuid=True),
            sa.ForeignKey("dataset_changesets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("author_id", UUID(as_uuid=True)),
        sa.Column("author_label", sa.String(length=200)),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_changeset_comments_tenant", "changeset_comments", ["tenant_id"])
    op.create_index("ix_changeset_comments_changeset", "changeset_comments", ["changeset_id"])
    op.execute("ALTER TABLE public.changeset_comments ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.changeset_comments FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY changeset_comments_isolation ON public.changeset_comments
        USING (tenant_id = public.nexo_current_tenant_id() OR public.nexo_is_platform_admin())
        WITH CHECK (
            tenant_id = public.nexo_current_tenant_id() OR public.nexo_is_platform_admin()
        )
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.changeset_comments TO nexo_app")

    _seed_permissions()


def _seed_permissions() -> None:
    conn = op.get_bind()
    definitions = (
        (GOVERNANCE_READ, "Ver gobernanza", "Consultar changesets, diff y comentarios."),
        (GOVERNANCE_SUBMIT, "Enviar a revisión", "Enviar changesets propios a revisión."),
        (
            GOVERNANCE_APPROVE,
            "Aprobar y publicar",
            "Aprobar, rechazar y publicar changesets.",
        ),
    )
    permission_ids: dict[str, object] = {}
    for key, name, description in definitions:
        row = conn.execute(
            sa.text("SELECT id FROM public.permissions WHERE key = :key"), {"key": key}
        ).fetchone()
        if row is None:
            permission_id = uuid4()
            conn.execute(
                sa.text(
                    """
                    INSERT INTO public.permissions
                        (id, key, resource, action, name, description)
                    VALUES
                        (:id, :key, 'governance', :action, :name, :description)
                    """
                ),
                {
                    "id": permission_id,
                    "key": key,
                    "action": key.split(":", 1)[1],
                    "name": name,
                    "description": description,
                },
            )
        else:
            permission_id = row[0]
        permission_ids[key] = permission_id
    assignments = {
        "org_admin": (GOVERNANCE_READ, GOVERNANCE_SUBMIT, GOVERNANCE_APPROVE),
        "reviewer": (GOVERNANCE_READ, GOVERNANCE_APPROVE),
        "editor": (GOVERNANCE_READ, GOVERNANCE_SUBMIT),
    }
    for role_key, keys in assignments.items():
        for key in keys:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO public.role_permissions
                        (id, tenant_id, role_id, permission_id)
                    SELECT gen_random_uuid(), r.tenant_id, r.id, :permission_id
                    FROM public.roles r
                    WHERE r.key = :role_key
                      AND NOT EXISTS (
                          SELECT 1 FROM public.role_permissions rp
                          WHERE rp.tenant_id = r.tenant_id
                            AND rp.role_id = r.id
                            AND rp.permission_id = :permission_id
                      )
                    """
                ),
                {"permission_id": permission_ids[key], "role_key": role_key},
            )


def downgrade() -> None:
    op.execute("SELECT set_config('app.is_platform_admin', 'true', true)")
    op.execute("DROP TABLE public.changeset_comments")
    op.drop_column("changeset_rows", "record_id")
    op.drop_constraint("ck_dataset_changesets_status", "dataset_changesets", type_="check")
    for column in (
        "published_version_id",
        "rejection_reason",
        "reviewed_by",
        "reviewed_at",
        "submitted_by",
        "submitted_at",
        "schema",
    ):
        op.drop_column("dataset_changesets", column)
    op.create_check_constraint(
        "ck_dataset_changesets_status",
        "dataset_changesets",
        "status IN ('draft', 'submitted', 'approved', 'rejected', 'published', 'rolled_back')",
    )
