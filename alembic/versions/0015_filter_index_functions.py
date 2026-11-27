"""Funciones LEAKPROOF para índices de filtros sobre atributos JSONB

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-25

Las políticas RLS impiden que PostgreSQL use condiciones no LEAKPROOF por
debajo de la barrera de seguridad. Las funciones envuelven la extracción y el
cast de ``records.attributes`` para que los índices de expresión sean
utilizables también con RLS activo.

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTIONS: tuple[str, ...] = (
    """
    CREATE OR REPLACE FUNCTION public.nexo_attr_text(attributes jsonb, field text)
    RETURNS text
    LANGUAGE plpgsql IMMUTABLE LEAKPROOF PARALLEL SAFE
    AS $$
    BEGIN
        RETURN attributes ->> field;
    END
    $$;
    """,
    """
    CREATE OR REPLACE FUNCTION public.nexo_attr_integer(attributes jsonb, field text)
    RETURNS integer
    LANGUAGE plpgsql IMMUTABLE LEAKPROOF PARALLEL SAFE
    AS $$
    BEGIN
        IF jsonb_typeof(attributes -> field) = 'number' THEN
            RETURN ((attributes ->> field)::numeric(20, 6))::integer;
        END IF;
        RETURN NULL;
    END
    $$;
    """,
    """
    CREATE OR REPLACE FUNCTION public.nexo_attr_float(attributes jsonb, field text)
    RETURNS double precision
    LANGUAGE plpgsql IMMUTABLE LEAKPROOF PARALLEL SAFE
    AS $$
    BEGIN
        IF jsonb_typeof(attributes -> field) = 'number' THEN
            RETURN (attributes ->> field)::double precision;
        END IF;
        RETURN NULL;
    END
    $$;
    """,
    """
    CREATE OR REPLACE FUNCTION public.nexo_attr_boolean(attributes jsonb, field text)
    RETURNS boolean
    LANGUAGE plpgsql IMMUTABLE LEAKPROOF PARALLEL SAFE
    AS $$
    BEGIN
        IF jsonb_typeof(attributes -> field) = 'boolean' THEN
            RETURN (attributes ->> field)::boolean;
        END IF;
        RETURN NULL;
    END
    $$;
    """,
)

DROP_FUNCTIONS: tuple[str, ...] = (
    "DROP FUNCTION IF EXISTS public.nexo_attr_boolean(jsonb, text)",
    "DROP FUNCTION IF EXISTS public.nexo_attr_float(jsonb, text)",
    "DROP FUNCTION IF EXISTS public.nexo_attr_integer(jsonb, text)",
    "DROP FUNCTION IF EXISTS public.nexo_attr_text(jsonb, text)",
)


def upgrade() -> None:
    for statement in FUNCTIONS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DROP_FUNCTIONS:
        op.execute(statement)
