#!/usr/bin/env python3
"""Genera registros sintéticos para pruebas de carga (100k/2M) en un dataset."""

from __future__ import annotations

import argparse
import asyncio
import time

import asyncpg

from nexo.bootstrap.settings import get_settings


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant", default="acme")
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--batch", type=int, default=10_000)
    parser.add_argument("--without-geometry", action="store_true")
    parser.add_argument("--clean", action="store_true")
    args = parser.parse_args()

    settings = get_settings()
    dsn = (settings.database_url or "").replace("postgresql+asyncpg://", "postgresql://")
    connection = await asyncpg.connect(dsn)
    try:
        row = await connection.fetchrow(
            """
            SELECT d.id, d.current_version_id, d.created_by
            FROM public.datasets d
            JOIN public.tenants t ON t.id = d.tenant_id
            WHERE t.slug = $1 AND d.slug = $2
            """,
            args.tenant,
            args.dataset,
        )
        if row is None:
            raise SystemExit("Dataset no encontrado. Créalo y publica su esquema antes.")
        dataset_id = row["id"]
        version_id = row["current_version_id"]
        if version_id is None:
            raise SystemExit("El dataset no tiene versión publicada.")
        actor_id = row["created_by"]

        await connection.execute(
            "DELETE FROM public.records WHERE dataset_id = $1 AND record_key LIKE '[\"LOAD-%'",
            dataset_id,
        )
        if args.clean:
            print("Registros de carga eliminados.")
            return 0

        started = time.perf_counter()
        inserted = 0
        for start in range(1, args.rows + 1, args.batch):
            end = min(args.rows, start + args.batch - 1)
            await connection.execute(
                """
                INSERT INTO public.records (
                    id, tenant_id, dataset_id, record_key, attributes, geometry, search,
                    created_version_id, updated_version_id, revision,
                    created_by, updated_by, created_at, updated_at
                )
                SELECT
                    gen_random_uuid(),
                    d.tenant_id,
                    d.id,
                    '["LOAD-' || g || '"]',
                    jsonb_build_object(
                        'codigo', 'LOAD-' || g,
                        'nombre', 'Carga sintética ' || g,
                        'categoria', 'load',
                        'valor', g
                    ),
                    CASE WHEN $4 THEN
                        ST_SetSRID(
                            ST_MakePoint(
                                -74.1 + (g % 1000) * 0.0001,
                                4.6 + (g % 1000) * 0.0001
                            ),
                            4326
                        )
                    ELSE NULL END,
                    to_tsvector('spanish', 'Carga sintética ' || g),
                    $2, $2, 1, $3, $3, now(), now()
                FROM public.datasets d, generate_series($1::int, $5::int) g
                WHERE d.id = $6
                """,
                start,
                version_id,
                actor_id,
                not args.without_geometry,
                end,
                dataset_id,
            )
            inserted += end - start + 1
            elapsed = time.perf_counter() - started
            rate = inserted / elapsed if elapsed else 0
            print(f"{inserted:,}/{args.rows:,} ({rate:,.0f} filas/s)", flush=True)
        elapsed = time.perf_counter() - started
        print(f"Listo: {inserted:,} registros en {elapsed:.1f}s")
        return 0
    finally:
        await connection.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
