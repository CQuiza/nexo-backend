#!/usr/bin/env python3
"""Carga y mide registros para validar la escala de la fase 06.

Uso (contra una base de desarrollo con un dataset publicado que tenga los
campos ``codigo`` y ``habitantes``):

    uv run python scripts/perf_records.py --dataset-id <uuid> --count 2000000

El script usa la conexión de mantenimiento (propietario) para insertar en lote
y ejecutar EXPLAIN ANALYZE. No se ejecuta en la suite normal.
"""

from __future__ import annotations

import argparse
import asyncio
import time
from uuid import UUID

from sqlalchemy import text

from nexo.bootstrap.settings import get_settings
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument("--count", type=int, default=2_000_000)
    args = parser.parse_args()
    dataset_id = UUID(args.dataset_id)
    settings = get_settings()
    database = Database(settings.maintenance_database_url)
    started = time.perf_counter()
    try:
        async with database.session(
            RequestContext(is_platform_admin=True, actor_label="perf-records")
        ) as session:
            await session.execute(text("SET LOCAL statement_timeout = '120s'"))
            await session.execute(
                text(
                    """
                    INSERT INTO public.records
                        (id, tenant_id, dataset_id, record_key, attributes, search)
                    SELECT gen_random_uuid(),
                           (SELECT tenant_id FROM public.datasets WHERE id = :dataset_id),
                           :dataset_id,
                           '["PERF-' || g || '"]',
                           jsonb_build_object(
                               'codigo', 'PERF-' || g,
                               'habitantes', g % 100000,
                               'nombre', 'Registro ' || g
                           ),
                           to_tsvector('spanish', 'Registro ' || g)
                    FROM generate_series(1, :count) AS g
                    """
                ),
                {"dataset_id": dataset_id, "count": args.count},
            )
            insert_seconds = time.perf_counter() - started
            filter_started = time.perf_counter()
            plan = (
                (
                    await session.execute(
                        text(
                            "EXPLAIN ANALYZE SELECT count(*) FROM public.records "
                            "WHERE dataset_id = :dataset_id AND is_deleted = false "
                            "AND ((attributes->>'habitantes')::integer) BETWEEN 100 AND 200"
                        ),
                        {"dataset_id": dataset_id},
                    )
                )
                .scalars()
                .all()
            )
            filter_seconds = time.perf_counter() - filter_started
            count = (
                await session.execute(
                    text("SELECT count(*) FROM public.records WHERE dataset_id = :dataset_id"),
                    {"dataset_id": dataset_id},
                )
            ).scalar_one()
    finally:
        await database.dispose()
    print(f"insertados={count} insert_s={insert_seconds:.2f} filter_s={filter_seconds:.3f}")
    print("\n".join(plan[-15:]))


if __name__ == "__main__":
    asyncio.run(main())
