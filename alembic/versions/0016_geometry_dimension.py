"""geometrías 2D/3D y dimensión declarada en campos geo

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-28

La columna records.geometry pasa de geometry(Geometry,4326) a geometry sin
typmod para conservar Z. La dimensión se declara por dataset en
dataset_fields.dimension y se valida en la aplicación.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SELECT set_config('app.is_platform_admin', 'true', true)")

    op.execute(
        "ALTER TABLE public.records "
        "ALTER COLUMN geometry TYPE geometry USING geometry"
    )
    op.execute(
        "ALTER TABLE public.records "
        "ADD CONSTRAINT ck_records_geometry_srid "
        "CHECK (geometry IS NULL OR ST_SRID(geometry) = 4326)"
    )
    op.execute(
        "ALTER TABLE public.records "
        "ADD CONSTRAINT ck_records_geometry_dimension "
        "CHECK (geometry IS NULL OR ST_NDims(geometry) IN (2, 3))"
    )

    op.execute(
        "ALTER TABLE public.dataset_fields "
        "ADD COLUMN dimension VARCHAR(10) NOT NULL DEFAULT '2d'"
    )
    op.execute(
        "ALTER TABLE public.dataset_fields "
        "ADD CONSTRAINT ck_dataset_fields_dimension "
        "CHECK (dimension IN ('2d', '3d'))"
    )
    op.execute(
        "UPDATE public.dataset_fields SET dimension = '2d' WHERE type = 'geo'"
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.nexo_mvt_tile(
            dataset_uuid uuid,
            tenant_uuid uuid,
            z integer,
            x integer,
            y integer,
            max_features integer DEFAULT 8000
        )
        RETURNS bytea
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            RETURN (
                SELECT ST_AsMVT(tile, 'layer', 4096, 'geom')
                FROM (
                    SELECT
                        r.id,
                        ST_AsMVTGeom(
                            ST_Transform(
                                ST_SimplifyPreserveTopology(
                                    ST_Force2D(r.geometry),
                                    CASE
                                        WHEN z < 8 THEN 0.01
                                        WHEN z < 12 THEN 0.002
                                        WHEN z < 14 THEN 0.0005
                                        ELSE 0
                                    END
                                ),
                                3857
                            ),
                            ST_TileEnvelope(z, x, y),
                            4096,
                            64,
                            true
                        ) AS geom
                    FROM public.records r
                    WHERE r.tenant_id = tenant_uuid
                      AND r.dataset_id = dataset_uuid
                      AND r.is_deleted = false
                      AND r.geometry IS NOT NULL
                      AND r.geometry && ST_Transform(ST_TileEnvelope(z, x, y), 4326)
                    ORDER BY r.id
                    LIMIT GREATEST(1, LEAST(max_features, 20000))
                ) AS tile
            );
        END;
        $$;
        """
    )


def downgrade() -> None:
    op.execute("SELECT set_config('app.is_platform_admin', 'true', true)")
    op.execute(
        "ALTER TABLE public.dataset_fields "
        "DROP CONSTRAINT IF EXISTS ck_dataset_fields_dimension"
    )
    op.execute("ALTER TABLE public.dataset_fields DROP COLUMN IF EXISTS dimension")
    op.execute(
        "ALTER TABLE public.records "
        "DROP CONSTRAINT IF EXISTS ck_records_geometry_dimension"
    )
    op.execute(
        "ALTER TABLE public.records "
        "DROP CONSTRAINT IF EXISTS ck_records_geometry_srid"
    )
    op.execute(
        "ALTER TABLE public.records "
        "ALTER COLUMN geometry TYPE geometry(Geometry,4326) "
        "USING ST_Force2D(geometry)"
    )
