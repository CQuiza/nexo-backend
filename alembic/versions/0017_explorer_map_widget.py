"""widget de mapa temático en tableros

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-23

Amplía el CHECK de dashboard_widgets.type para aceptar el tipo 'map'.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONSTRAINT = "ck_dashboard_widgets_type"
_WITH_MAP = "type IN ('kpi', 'bar', 'line', 'pie', 'table', 'map')"
_WITHOUT_MAP = "type IN ('kpi', 'bar', 'line', 'pie', 'table')"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "dashboard_widgets", type_="check")
    op.create_check_constraint(_CONSTRAINT, "dashboard_widgets", _WITH_MAP)


def downgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "dashboard_widgets", type_="check")
    op.create_check_constraint(_CONSTRAINT, "dashboard_widgets", _WITHOUT_MAP)
