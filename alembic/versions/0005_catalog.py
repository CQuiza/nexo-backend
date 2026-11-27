"""catalog, dataset versions and schema metadata

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-19

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import CITEXT, JSONB, UUID

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "categories",
    "datasets",
    "dataset_versions",
    "dataset_fields",
    "dataset_field_indexes",
    "attachments",
)


def upgrade() -> None:
    op.execute("SELECT set_config('app.is_platform_admin', 'true', true)")

    op.create_table(
        "categories",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("key", CITEXT(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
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
        sa.UniqueConstraint("tenant_id", "key", name="uq_categories_tenant_key"),
    )
    op.create_index("ix_categories_tenant", "categories", ["tenant_id"])

    op.create_table(
        "datasets",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("slug", CITEXT(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "dependency_id",
            UUID(as_uuid=True),
            sa.ForeignKey("dependencies.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "category_id",
            UUID(as_uuid=True),
            sa.ForeignKey("categories.id", ondelete="SET NULL"),
        ),
        sa.Column("visibility", sa.String(length=20), nullable=False, server_default="private"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("license", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("tags", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("dcat", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("style", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("current_version_id", UUID(as_uuid=True)),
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
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "visibility IN ('private', 'internal', 'public')",
            name="ck_datasets_visibility",
        ),
        sa.CheckConstraint("status IN ('active', 'archived')", name="ck_datasets_status"),
        sa.UniqueConstraint("tenant_id", "slug", name="uq_datasets_tenant_slug"),
    )
    op.create_index("ix_datasets_tenant", "datasets", ["tenant_id"])
    op.create_index("ix_datasets_dependency", "datasets", ["dependency_id"])
    op.create_index("ix_datasets_category", "datasets", ["category_id"])
    op.create_index("ix_datasets_status", "datasets", ["status"])
    op.create_index("ix_datasets_tags", "datasets", ["tags"], postgresql_using="gin")

    op.create_table(
        "dataset_versions",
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
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="draft"),
        sa.Column("schema", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("schema_hash", sa.String(length=64), nullable=False, server_default=""),
        sa.Column(
            "base_version_id",
            UUID(as_uuid=True),
            sa.ForeignKey("dataset_versions.id", ondelete="SET NULL"),
        ),
        sa.Column("changeset_id", UUID(as_uuid=True)),
        sa.Column("created_by", UUID(as_uuid=True)),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("stats", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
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
            "status IN ('draft', 'published', 'superseded')",
            name="ck_dataset_versions_status",
        ),
        sa.UniqueConstraint("dataset_id", "version_number", name="uq_dataset_versions_number"),
    )
    op.create_index("ix_dataset_versions_tenant", "dataset_versions", ["tenant_id"])
    op.create_index("ix_dataset_versions_dataset", "dataset_versions", ["dataset_id"])
    op.create_index("ix_dataset_versions_status", "dataset_versions", ["status"])
    op.create_index(
        "uq_dataset_versions_published",
        "dataset_versions",
        ["dataset_id"],
        unique=True,
        postgresql_where=sa.text("status = 'published'"),
    )

    op.create_foreign_key(
        "fk_datasets_current_version",
        "datasets",
        "dataset_versions",
        ["current_version_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "dataset_fields",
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
        sa.Column(
            "version_id",
            UUID(as_uuid=True),
            sa.ForeignKey("dataset_versions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", CITEXT(), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("type", sa.String(length=20), nullable=False),
        sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("masking", sa.String(length=20), nullable=False, server_default="none"),
        sa.Column("searchable", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("sortable", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("filterable", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("aggregatable", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("options", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("validation", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("relation", JSONB()),
        sa.Column("style", JSONB()),
        sa.Column("geo_role", sa.String(length=20)),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("default_value", JSONB()),
        sa.Column("help_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_key", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.UniqueConstraint("version_id", "name", name="uq_dataset_fields_name"),
    )
    op.create_index("ix_dataset_fields_tenant", "dataset_fields", ["tenant_id"])
    op.create_index("ix_dataset_fields_dataset", "dataset_fields", ["dataset_id"])
    op.create_index("ix_dataset_fields_version", "dataset_fields", ["version_id"])

    op.create_table(
        "dataset_field_indexes",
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
        sa.Column("field_name", CITEXT(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False, server_default="btree"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "dataset_id",
            "field_name",
            "kind",
            name="uq_dataset_field_indexes_scope",
        ),
    )
    op.create_index("ix_dataset_field_indexes_tenant", "dataset_field_indexes", ["tenant_id"])
    op.create_index("ix_dataset_field_indexes_dataset", "dataset_field_indexes", ["dataset_id"])

    op.create_table(
        "attachments",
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
        sa.Column("record_id", UUID(as_uuid=True)),
        sa.Column("object_key", sa.String(length=500), nullable=False),
        sa.Column("filename", sa.String(length=300), nullable=False),
        sa.Column("content_type", sa.String(length=120), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("uploaded_by", UUID(as_uuid=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_attachments_tenant", "attachments", ["tenant_id"])
    op.create_index("ix_attachments_dataset", "attachments", ["dataset_id"])
    op.create_index("ix_attachments_record", "attachments", ["record_id"])

    op.create_foreign_key(
        "fk_dataset_acl_dataset",
        "dataset_acl",
        "datasets",
        ["dataset_id"],
        ["id"],
        ondelete="CASCADE",
    )

    for table in TABLES:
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
        GRANT SELECT, INSERT, UPDATE, DELETE ON
            public.categories,
            public.datasets,
            public.dataset_versions,
            public.dataset_fields,
            public.dataset_field_indexes,
            public.attachments
        TO nexo_app
        """
    )


def downgrade() -> None:
    op.execute("SELECT set_config('app.is_platform_admin', 'true', true)")
    op.drop_constraint("fk_dataset_acl_dataset", "dataset_acl", type_="foreignkey")
    op.drop_constraint("fk_datasets_current_version", "datasets", type_="foreignkey")
    for table in (
        "attachments",
        "dataset_field_indexes",
        "dataset_fields",
        "dataset_versions",
        "datasets",
        "categories",
    ):
        op.drop_table(table)
