"""remote connectors and runs

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-20

"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

from nexo.authorization.domain.catalog import CONNECTOR_MANAGE, CONNECTOR_READ

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SELECT set_config('app.is_platform_admin', 'true', true)")

    op.create_table(
        "connectors",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "dataset_id",
            UUID(as_uuid=True),
            sa.ForeignKey("datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("type", sa.String(length=20), nullable=False),
        sa.Column("config", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("secrets_encrypted", sa.Text(), nullable=False, server_default=""),
        sa.Column("mapping", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("schedule_cron", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("timezone", sa.String(length=80), nullable=False, server_default="UTC"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("full_refresh", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("incremental_field", sa.String(length=100)),
        sa.Column("max_failures", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("failure_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("watermark", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("last_run_at", sa.DateTime(timezone=True)),
        sa.Column("next_run_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", UUID(as_uuid=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "type IN ('url', 'ckan', 'socrata', 'sql', 'rest')",
            name="ck_connectors_type",
        ),
        sa.UniqueConstraint("tenant_id", "name", name="uq_connectors_tenant_name"),
    )
    op.create_index("ix_connectors_tenant", "connectors", ["tenant_id"])
    op.create_index("ix_connectors_dataset", "connectors", ["dataset_id"])
    op.create_index("ix_connectors_next_run", "connectors", ["enabled", "next_run_at"])

    op.create_table(
        "connector_runs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "connector_id",
            UUID(as_uuid=True),
            sa.ForeignKey("connectors.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="running"),
        sa.Column("trigger", sa.String(length=20), nullable=False, server_default="manual"),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("stats", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error", sa.Text()),
        sa.Column("changeset_id", UUID(as_uuid=True)),
    )
    op.create_index("ix_connector_runs_tenant", "connector_runs", ["tenant_id"])
    op.create_index("ix_connector_runs_connector", "connector_runs", ["connector_id", "started_at"])
    op.create_index("ix_connector_runs_status", "connector_runs", ["status"])

    for table in ("connectors", "connector_runs"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {table}_isolation ON public.{table}
            USING (tenant_id = public.nexo_current_tenant_id() OR public.nexo_is_platform_admin())
            WITH CHECK (
                tenant_id = public.nexo_current_tenant_id()
                OR public.nexo_is_platform_admin()
            )
            """
        )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON "
        "public.connectors, public.connector_runs TO nexo_app"
    )

    _seed_connector_permissions()


def _seed_connector_permissions() -> None:
    conn = op.get_bind()
    for key, name, description in (
        (CONNECTOR_READ, "Ver conectores", "Consultar conectores y sus ejecuciones."),
        (
            CONNECTOR_MANAGE,
            "Administrar conectores",
            "Crear, probar y ejecutar conectores.",
        ),
    ):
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
                        (:id, :key, 'connector', :action, :name, :description)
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
        conn.execute(
            sa.text(
                """
                INSERT INTO public.role_permissions (id, tenant_id, role_id, permission_id)
                SELECT gen_random_uuid(), r.tenant_id, r.id, :permission_id
                FROM public.roles r
                WHERE r.key = 'org_admin'
                  AND NOT EXISTS (
                      SELECT 1 FROM public.role_permissions rp
                      WHERE rp.tenant_id = r.tenant_id
                        AND rp.role_id = r.id
                        AND rp.permission_id = :permission_id
                  )
                """
            ),
            {"permission_id": permission_id},
        )


def downgrade() -> None:
    op.execute("SELECT set_config('app.is_platform_admin', 'true', true)")
    op.execute("DROP TABLE public.connector_runs")
    op.execute("DROP TABLE public.connectors")
