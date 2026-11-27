"""dynamic records, revisions and record indexes

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-20

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SELECT set_config('app.is_platform_admin', 'true', true)")

    op.create_table(
        "records",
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
        sa.Column("record_key", sa.String(length=512), nullable=False),
        sa.Column("attributes", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("geometry", sa.Text()),
        sa.Column("search", sa.Text()),
        sa.Column("created_version_id", UUID(as_uuid=True)),
        sa.Column("updated_version_id", UUID(as_uuid=True)),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_by", UUID(as_uuid=True)),
        sa.Column("updated_by", UUID(as_uuid=True)),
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
    )
    op.execute(
        "ALTER TABLE public.records ALTER COLUMN geometry TYPE geometry(Geometry, 4326) USING NULL"
    )
    op.execute("ALTER TABLE public.records ALTER COLUMN search TYPE tsvector USING NULL")

    op.create_index("ix_records_tenant", "records", ["tenant_id"])
    op.create_index("ix_records_dataset", "records", ["dataset_id"])
    op.create_index(
        "ix_records_key",
        "records",
        ["tenant_id", "dataset_id", "record_key"],
    )
    op.create_index(
        "uq_records_dataset_key",
        "records",
        ["dataset_id", "record_key"],
        unique=True,
        postgresql_where=sa.text("is_deleted = false"),
    )
    op.create_index(
        "ix_records_attributes",
        "records",
        ["attributes"],
        postgresql_using="gin",
        postgresql_ops={"attributes": "jsonb_path_ops"},
    )
    op.create_index("ix_records_search", "records", ["search"], postgresql_using="gin")
    op.create_index("ix_records_geometry", "records", ["geometry"], postgresql_using="gist")
    op.create_index(
        "ix_records_dataset_updated",
        "records",
        ["dataset_id", "updated_at"],
    )

    op.create_table(
        "record_revisions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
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
        sa.Column("record_id", UUID(as_uuid=True), nullable=False),
        sa.Column("version_id", UUID(as_uuid=True)),
        sa.Column("operation", sa.String(length=20), nullable=False),
        sa.Column("before", JSONB()),
        sa.Column("after", JSONB()),
        sa.Column("actor_id", UUID(as_uuid=True)),
        sa.Column("actor_label", sa.String(length=200)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_record_revisions_tenant", "record_revisions", ["tenant_id"])
    op.create_index("ix_record_revisions_record", "record_revisions", ["record_id", "created_at"])
    op.create_index("ix_record_revisions_dataset", "record_revisions", ["dataset_id"])

    for table in ("records", "record_revisions"):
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
        """
        CREATE OR REPLACE FUNCTION public.nexo_prevent_record_revision_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'record_revisions es append-only';
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER record_revisions_append_only
        BEFORE UPDATE ON public.record_revisions
        FOR EACH ROW EXECUTE FUNCTION public.nexo_prevent_record_revision_mutation()
        """
    )

    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON public.records TO nexo_app")
    op.execute("GRANT SELECT, INSERT ON public.record_revisions TO nexo_app")
    op.execute("REVOKE UPDATE, DELETE ON public.record_revisions FROM nexo_app")
    op.execute("GRANT USAGE, SELECT ON SEQUENCE public.record_revisions_id_seq TO nexo_app")


def downgrade() -> None:
    op.execute("SELECT set_config('app.is_platform_admin', 'true', true)")
    op.execute("DROP TRIGGER IF EXISTS record_revisions_append_only ON public.record_revisions")
    op.execute("DROP TABLE public.record_revisions")
    op.execute("DROP TABLE public.records")
    op.execute("DROP FUNCTION IF EXISTS public.nexo_prevent_record_revision_mutation()")
