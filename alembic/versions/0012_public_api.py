"""public API quotas

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-20

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "api_keys",
        sa.Column("daily_quota", sa.Integer(), nullable=False, server_default="10000"),
    )
    op.add_column(
        "api_keys",
        sa.Column("monthly_quota", sa.Integer(), nullable=False, server_default="200000"),
    )
    op.add_column(
        "api_keys",
        sa.Column("daily_used", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "api_keys",
        sa.Column("monthly_used", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("api_keys", sa.Column("usage_date", sa.Date()))
    op.add_column("api_keys", sa.Column("usage_month", sa.String(length=7)))


def downgrade() -> None:
    for column in (
        "usage_month",
        "usage_date",
        "monthly_used",
        "daily_used",
        "monthly_quota",
        "daily_quota",
    ):
        op.drop_column("api_keys", column)
