"""GIS tile function

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-20

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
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
                                    r.geometry,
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
    op.execute(
        "REVOKE ALL ON FUNCTION public.nexo_mvt_tile("
        "uuid, uuid, integer, integer, integer, integer) FROM PUBLIC"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.nexo_mvt_tile("
        "uuid, uuid, integer, integer, integer, integer) FROM nexo_app"
    )


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION IF EXISTS public.nexo_mvt_tile("
        "uuid, uuid, integer, integer, integer, integer)"
    )
