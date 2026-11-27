# Carga y rendimiento

Scripts para generar datos sintéticos y medir NEXO. No ejecutar contra producción.

| Archivo | Uso |
|---|---|
| `generate_records.py` | Inserta 100k/2M registros por SQL en un dataset publicado. |
| `generate_csv.py` | Genera CSV de N filas para ingesta. |
| `generate_geojson.py` | Genera GeoJSON de N features con polígonos; `--padding` infla propiedades para pruebas de 500 MB. |
| `api_bench.py` | Benchmark HTTP con p50/p95/p99 y metas del PRD. |
| `api.js` | k6: catálogo, detalle, registros y tablero con 50 VUs. |
| `tiles.js` | k6: teselas zoom 10, 14 y 16. |

## Preparación

1. Crear un dataset `carga-perf` con esquema `codigo`, `nombre`, `categoria`, `valor`, `geom`.
2. Publicarlo.
3. Generar datos:

```bash
scripts/load/generate_records.py --dataset carga-perf --rows 100000
```

## Benchmark

```bash
scripts/load/api_bench.py --base-url http://127.0.0.1:8000 \
  --host acme.localhost --dataset carga-perf --requests 50 --concurrency 5
```

## k6

```bash
k6 run -e BASE_URL=http://127.0.0.1:8000 -e HOST=acme.localhost \
  -e DATASET_ID=<uuid> scripts/load/api.js
k6 run -e BASE_URL=http://127.0.0.1:8000 -e HOST=acme.localhost \
  -e LAYER_ID=<uuid> scripts/load/tiles.js
```

Las metas y el procedimiento completo están en `docs/release/performance.md`.
