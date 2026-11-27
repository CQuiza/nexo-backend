"""organization, rbac and dataset ACL

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-19

"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import CITEXT, UUID

from nexo.authorization.domain.catalog import PERMISSIONS, SYSTEM_ROLES

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SELECT set_config('app.is_platform_admin', 'true', true)")
    op.create_table(
        "permissions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("key", CITEXT(), nullable=False, unique=True),
        sa.Column("resource", sa.String(length=60), nullable=False),
        sa.Column("action", sa.String(length=60), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )

    op.create_table(
        "role_permissions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "role_id",
            UUID(as_uuid=True),
            sa.ForeignKey("roles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "permission_id",
            UUID(as_uuid=True),
            sa.ForeignKey("permissions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "role_id",
            "permission_id",
            name="uq_role_permissions_tenant_role_permission",
        ),
    )
    op.create_index("ix_role_permissions_tenant", "role_permissions", ["tenant_id"])
    op.create_index("ix_role_permissions_role", "role_permissions", ["role_id"])

    op.create_table(
        "membership_dependencies",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "membership_id",
            UUID(as_uuid=True),
            sa.ForeignKey("memberships.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "dependency_id",
            UUID(as_uuid=True),
            sa.ForeignKey("dependencies.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "membership_id",
            "dependency_id",
            name="uq_membership_dependencies_scope",
        ),
    )
    op.create_index("ix_membership_dependencies_tenant", "membership_dependencies", ["tenant_id"])
    op.create_index(
        "ix_membership_dependencies_membership", "membership_dependencies", ["membership_id"]
    )
    op.create_index(
        "ix_membership_dependencies_dependency", "membership_dependencies", ["dependency_id"]
    )

    op.create_table(
        "dataset_acl",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("dataset_id", UUID(as_uuid=True), nullable=False),
        sa.Column("principal_type", sa.String(length=20), nullable=False),
        sa.Column("principal_id", UUID(as_uuid=True), nullable=False),
        sa.Column("can_read", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("can_write", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("can_approve", sa.Boolean(), nullable=False, server_default=sa.text("false")),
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
            "principal_type IN ('user', 'role')", name="ck_dataset_acl_principal_type"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "dataset_id",
            "principal_type",
            "principal_id",
            name="uq_dataset_acl_principal",
        ),
    )
    op.create_index("ix_dataset_acl_tenant", "dataset_acl", ["tenant_id"])
    op.create_index("ix_dataset_acl_dataset", "dataset_acl", ["tenant_id", "dataset_id"])

    op.execute(
        "ALTER TABLE public.membership_roles DROP CONSTRAINT uq_membership_roles_membership_role"
    )
    op.add_column(
        "membership_roles",
        sa.Column(
            "dependency_id",
            UUID(as_uuid=True),
            sa.ForeignKey("dependencies.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index("ix_membership_roles_dependency", "membership_roles", ["dependency_id"])
    op.execute(
        "ALTER TABLE public.membership_roles "
        "ADD CONSTRAINT uq_membership_roles_scope "
        "UNIQUE NULLS NOT DISTINCT (membership_id, role_id, dependency_id)"
    )

    for table in ("permissions", "role_permissions", "membership_dependencies", "dataset_acl"):
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")

    op.execute(
        """
        CREATE POLICY permissions_read ON public.permissions
        USING (true)
        WITH CHECK (public.nexo_is_platform_admin())
        """
    )
    for table in ("role_permissions", "membership_dependencies", "dataset_acl"):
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

    # El directorio de miembros necesita leer los usuarios del propio tenant.
    op.execute("DROP POLICY users_isolation ON public.users")
    op.execute(
        """
        CREATE POLICY users_isolation ON public.users
        USING (
            id = public.nexo_current_user_id()
            OR public.nexo_is_platform_admin()
            OR EXISTS (
                SELECT 1 FROM public.memberships m
                WHERE m.user_id = users.id
                  AND m.tenant_id = public.nexo_current_tenant_id()
            )
        )
        WITH CHECK (
            id = public.nexo_current_user_id() OR public.nexo_is_platform_admin()
        )
        """
    )

    op.execute("GRANT SELECT ON public.permissions TO nexo_app")
    op.execute(
        """
        GRANT SELECT, INSERT, UPDATE, DELETE ON
            public.role_permissions,
            public.membership_dependencies,
            public.dataset_acl
        TO nexo_app
        """
    )

    _seed_permissions()
    _backfill_system_roles()


def _seed_permissions() -> None:
    rows = [
        {
            "id": uuid4(),
            "key": definition.key,
            "resource": definition.resource,
            "action": definition.action,
            "name": definition.name,
            "description": definition.description,
        }
        for definition in PERMISSIONS
    ]
    permission_table = sa.table(
        "permissions",
        sa.column("id", UUID(as_uuid=True)),
        sa.column("key", CITEXT()),
        sa.column("resource", sa.String()),
        sa.column("action", sa.String()),
        sa.column("name", sa.String()),
        sa.column("description", sa.Text()),
    )
    op.bulk_insert(permission_table, rows)


def _backfill_system_roles() -> None:
    conn = op.get_bind()
    permission_ids = {
        str(key): permission_id
        for key, permission_id in conn.execute(
            sa.text("SELECT key, id FROM public.permissions")
        ).all()
    }
    tenants = [row[0] for row in conn.execute(sa.text("SELECT id FROM public.tenants")).all()]
    for tenant_id in tenants:
        existing = {
            str(key): role_id
            for key, role_id in conn.execute(
                sa.text("SELECT key, id FROM public.roles WHERE tenant_id = :tenant_id"),
                {"tenant_id": tenant_id},
            ).all()
        }
        for key, definition in SYSTEM_ROLES.items():
            role_id = existing.get(key)
            if role_id is None:
                role_id = uuid4()
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO public.roles
                            (id, tenant_id, key, name, description, is_system)
                        VALUES
                            (:id, :tenant_id, :key, :name, :description, true)
                        """
                    ),
                    {
                        "id": role_id,
                        "tenant_id": tenant_id,
                        "key": key,
                        "name": definition.name,
                        "description": definition.description,
                    },
                )
            else:
                conn.execute(
                    sa.text(
                        """
                        UPDATE public.roles
                        SET name = :name, description = :description, is_system = true
                        WHERE id = :role_id
                        """
                    ),
                    {
                        "name": definition.name,
                        "description": definition.description,
                        "role_id": role_id,
                    },
                )
            for permission_key in definition.permissions:
                permission_id = permission_ids.get(permission_key)
                if permission_id is None:
                    continue
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO public.role_permissions
                            (id, tenant_id, role_id, permission_id)
                        SELECT :id, :tenant_id, :role_id, :permission_id
                        WHERE NOT EXISTS (
                            SELECT 1 FROM public.role_permissions
                            WHERE tenant_id = :tenant_id
                              AND role_id = :role_id
                              AND permission_id = :permission_id
                        )
                        """
                    ),
                    {
                        "id": uuid4(),
                        "tenant_id": tenant_id,
                        "role_id": role_id,
                        "permission_id": permission_id,
                    },
                )


def downgrade() -> None:
    op.execute("SELECT set_config('app.is_platform_admin', 'true', true)")
    op.execute("DROP POLICY users_isolation ON public.users")
    op.execute(
        """
        CREATE POLICY users_isolation ON public.users
        USING (id = public.nexo_current_user_id() OR public.nexo_is_platform_admin())
        WITH CHECK (id = public.nexo_current_user_id() OR public.nexo_is_platform_admin())
        """
    )
    op.execute(
        """
        DELETE FROM public.membership_roles a
        USING public.membership_roles b
        WHERE a.membership_id = b.membership_id
          AND a.role_id = b.role_id
          AND a.id < b.id
        """
    )
    op.execute("ALTER TABLE public.membership_roles DROP CONSTRAINT uq_membership_roles_scope")
    op.drop_index("ix_membership_roles_dependency", table_name="membership_roles")
    op.drop_column("membership_roles", "dependency_id")
    op.create_unique_constraint(
        "uq_membership_roles_membership_role",
        "membership_roles",
        ["membership_id", "role_id"],
    )
    for table in (
        "dataset_acl",
        "membership_dependencies",
        "role_permissions",
        "permissions",
    ):
        op.drop_table(table)
