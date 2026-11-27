"""analytics dashboards, widgets, cache and exports

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-20

"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

from nexo.authorization.domain.catalog import (
    ANALYTICS_EXPORT,
    ANALYTICS_PUBLISH,
    ANALYTICS_READ,
    ANALYTICS_WRITE,
)

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SELECT set_config('app.is_platform_admin', 'true', true)")

    op.create_table(
        "dashboards",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("visibility", sa.String(length=20), nullable=False, server_default="private"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
        sa.Column("layout", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("filters", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("published_by", UUID(as_uuid=True)),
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
        sa.UniqueConstraint("tenant_id", "slug", name="uq_dashboards_tenant_slug"),
        sa.CheckConstraint(
            "visibility IN ('private', 'internal', 'public')",
            name="ck_dashboards_visibility",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_dashboards_status",
        ),
    )
    op.create_index("ix_dashboards_tenant", "dashboards", ["tenant_id"])

    op.create_table(
        "dashboard_widgets",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "dashboard_id",
            UUID(as_uuid=True),
            sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "dataset_id",
            UUID(as_uuid=True),
            sa.ForeignKey("datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("type", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("config", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("width", sa.Integer(), nullable=False, server_default="6"),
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
            "type IN ('kpi', 'bar', 'line', 'pie', 'table')",
            name="ck_dashboard_widgets_type",
        ),
        sa.CheckConstraint("width BETWEEN 3 AND 12", name="ck_dashboard_widgets_width"),
    )
    op.create_index("ix_dashboard_widgets_tenant", "dashboard_widgets", ["tenant_id"])
    op.create_index("ix_dashboard_widgets_dashboard", "dashboard_widgets", ["dashboard_id"])
    op.create_index("ix_dashboard_widgets_dataset", "dashboard_widgets", ["dataset_id"])

    op.create_table(
        "dashboard_cache",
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
        sa.Column("cache_key", sa.String(length=64), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("cache_key", name="uq_dashboard_cache_key"),
    )
    op.create_index("ix_dashboard_cache_tenant", "dashboard_cache", ["tenant_id"])
    op.create_index("ix_dashboard_cache_dataset", "dashboard_cache", ["dataset_id"])
    op.create_index("ix_dashboard_cache_expires", "dashboard_cache", ["expires_at"])

    op.create_table(
        "analytics_exports",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "dashboard_id",
            UUID(as_uuid=True),
            sa.ForeignKey("dashboards.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("widget_id", UUID(as_uuid=True)),
        sa.Column("format", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="queued"),
        sa.Column("object_key", sa.String(length=500)),
        sa.Column("content_type", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("filters", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("error", sa.Text()),
        sa.Column("requested_by", UUID(as_uuid=True)),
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
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("format IN ('csv', 'pdf')", name="ck_analytics_exports_format"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'ready', 'failed', 'expired')",
            name="ck_analytics_exports_status",
        ),
    )
    op.create_index("ix_analytics_exports_tenant", "analytics_exports", ["tenant_id"])
    op.create_index("ix_analytics_exports_dashboard", "analytics_exports", ["dashboard_id"])

    for table in ("dashboards", "dashboard_widgets", "dashboard_cache", "analytics_exports"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {table}_isolation ON public.{table}
            USING (
                tenant_id = public.nexo_current_tenant_id()
                OR public.nexo_is_platform_admin()
            )
            WITH CHECK (
                tenant_id = public.nexo_current_tenant_id()
                OR public.nexo_is_platform_admin()
            )
            """
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO nexo_app")

    _seed_permissions()


def _seed_permissions() -> None:
    conn = op.get_bind()
    definitions = (
        (ANALYTICS_READ, "Ver tableros", "Consultar tableros y sus widgets."),
        (ANALYTICS_WRITE, "Editar tableros", "Crear y modificar tableros y widgets."),
        (
            ANALYTICS_PUBLISH,
            "Publicar tableros",
            "Publicar o archivar tableros analíticos.",
        ),
        (ANALYTICS_EXPORT, "Exportar tableros", "Generar CSV y PDF de tableros."),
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
                        (:id, :key, 'analytics', :action, :name, :description)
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
        "org_admin": (ANALYTICS_READ, ANALYTICS_WRITE, ANALYTICS_PUBLISH, ANALYTICS_EXPORT),
        "reviewer": (ANALYTICS_READ, ANALYTICS_PUBLISH, ANALYTICS_EXPORT),
        "editor": (ANALYTICS_READ, ANALYTICS_WRITE, ANALYTICS_EXPORT),
        "viewer": (ANALYTICS_READ, ANALYTICS_EXPORT),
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
    for table in ("analytics_exports", "dashboard_cache", "dashboard_widgets", "dashboards"):
        op.execute(f"DROP TABLE IF EXISTS public.{table} CASCADE")
    op.execute(
        "DELETE FROM public.role_permissions WHERE permission_id IN "
        "(SELECT id FROM public.permissions WHERE resource = 'analytics')"
    )
    op.execute("DELETE FROM public.permissions WHERE resource = 'analytics'")
