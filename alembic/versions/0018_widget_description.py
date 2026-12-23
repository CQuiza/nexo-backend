"""descripción de widgets de tablero

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-23

Añade dashboard_widgets.description para explicar el propósito del widget al público.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "dashboard_widgets",
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("dashboard_widgets", "description")
