# NEXO Backend

API de NEXO: FastAPI async, SQLAlchemy 2, Alembic, Celery/RabbitMQ, PostgreSQL/PostGIS y MinIO.

## Requisitos

- Python 3.12 y `uv` (o Docker).
- PostgreSQL/PostGIS, RabbitMQ y MinIO accesibles por `.env`.

## Arranque

```bash
cp .env.example .env
uv sync --extra dev
uv run alembic upgrade head
uv run uvicorn nexo.main:app --reload --port 8000
```

Sin `uv` en el host:

```bash
docker run --rm -it --network host -v "$PWD":/app -w /app \
  --env-file .env ghcr.io/astral-sh/uv:python3.12-bookworm \
  sh -c "uv sync --extra dev && uv run alembic upgrade head && uv run uvicorn nexo.main:app --host 0.0.0.0 --port 8000"
```

Endpoints base:

- `GET /health/live`
- `GET /health/ready`
- `GET /openapi.json`
- `GET /docs` (solo fuera de producción)

## Tenancy (fase 02)

```bash
make seed-dev          # crea acme.localhost y beta.localhost (idempotente)
make migrate-test      # aplica migraciones a TEST_DATABASE_URL
```

- `GET /api/v1/tenant` resuelve por `Host` (`acme.localhost`) o por `DEFAULT_TENANT_SLUG` en desarrollo.
- `GET /api/v1/platform/tenants` requiere sesión de plataforma (`Bearer` JWT) con TOTP; no existe token estático.
- `POST /api/v1/platform/tenants/{id}/impersonate` devuelve un token temporal para `X-Impersonation-Token`.

La guía de RLS está en [`../docs/tenancy-rls.md`](../docs/tenancy-rls.md).

## Identidad (fase 03)

- `POST /api/v1/auth/login`, `/login/mfa`, `/totp/setup`, `/totp/verify`, `/refresh`, `/logout`, `/me`.
- `POST /api/v1/auth/invitations` y `/invitations/accept`; `POST /api/v1/auth/password/forgot` y `/password/reset`.
- `GET|POST /api/v1/auth/api-keys` y `DELETE /api/v1/auth/api-keys/{id}`.
- `POST /api/v1/platform/auth/login` (TOTP obligatorio), `/refresh`, `/logout`, `/me`.
- El refresh viaja en cookie `HttpOnly`; las mutaciones exigen `X-CSRF-Token`.
- `make seed-dev` crea `admin@acme.example.org` y `platform@nexo.example.org` con las contraseñas del `.env`.

Flujos y configuración en [`../docs/auth.md`](../docs/auth.md).

## Organización y RBAC (fase 04)

- `GET|POST /api/v1/organization/dependencies`; `PATCH|DELETE /api/v1/organization/dependencies/{id}`.
- `GET|POST /api/v1/organization/roles`; `PUT /api/v1/organization/roles/{id}/permissions`.
- `GET /api/v1/organization/permissions` y `GET /api/v1/organization/members`.
- `GET|PUT /api/v1/organization/datasets/{dataset_id}/acl` (404 si el actor no puede verlo).
- Roles de sistema `org_admin`, `reviewer`, `editor`, `viewer`; roles propios por tenant.

Reglas y semántica en [`../docs/rbac.md`](../docs/rbac.md).

## Catálogo (fase 05)

- `GET|POST /api/v1/catalog/categories` y `GET|POST /api/v1/catalog/datasets`.
- `GET|PATCH|DELETE /api/v1/catalog/datasets/{id}`; `GET|POST /api/v1/catalog/datasets/{id}/versions`.
- `PUT /api/v1/catalog/versions/{id}/schema`, `POST /api/v1/catalog/versions/{id}/publish` y `POST /api/v1/catalog/schema/validate`.
- `GET /api/v1/public/catalog/{id}` devuelve solo datasets públicos publicados y campos públicos.

Esquema, evolución y masking en [`../docs/catalog.md`](../docs/catalog.md).

## Registros (fase 06)

- `GET|POST /api/v1/catalog/datasets/{id}/records` con `q`, `filter`, `sort`, `cursor`, `bbox` y `limit`.
- `PATCH|DELETE /api/v1/records/{id}` con `expected_revision`.
- `GET /api/v1/records/{id}/revisions`, `POST /api/v1/catalog/datasets/{id}/indexes/rebuild`.
- `GET /api/v1/catalog/datasets/{id}/records/export?format=csv|geojson|kml`.

Detalle en [`../docs/records.md`](../docs/records.md).

## Ingesta (fase 07)

- `POST /api/v1/ingestion/jobs` devuelve URL prefirmada; `POST /jobs/{id}/confirm` encola el parse.
- `PUT /jobs/{id}/mapping`, `POST /jobs/{id}/stage`, `cancel`, `retry`, `preview` y `errors.csv`.
- Workers Celery `nexo.ingestion.parse_job` y `nexo.ingestion.cleanup`.
- Parsers CSV/XLSX/GeoJSON/Shapefile/KML/GPKG con reproyección y validación de seguridad.

Detalle en [`../docs/ingestion.md`](../docs/ingestion.md).

## Conectores (fase 08)

- `GET|POST /api/v1/connectors`; CRUD en `/{id}`.
- `POST /connectors/test`, `POST /connectors/{id}/test`, `GET /connectors/{id}/preview`.
- `POST /connectors/{id}/run` y `GET /connectors/{id}/runs`.
- Tipos URL/CKAN/Socrata/SQL/REST, secretos cifrados y scheduler Celery `nexo.connectors.tick`.

Detalle en [`../docs/connectors.md`](../docs/connectors.md).

## Gobernanza (fase 09)

- `GET /api/v1/governance/changesets` y detalle/diff/comentarios.
- `POST .../submit`, `/review`, `/approve`, `/reject`, `/reopen`, `/rebase`, `/cancel`, `/publish`.
- `POST /api/v1/governance/datasets/{id}/rollback`.

Flujo y garantías en [`../docs/governance.md`](../docs/governance.md).

## GIS y teselas (fase 10)

- `GET /api/v1/gis/layers` y `/gis/datasets/{id}/style`.
- `GET /api/v1/gis/datasets/{id}/tiles/{z}/{x}/{y}` con ETag; token para capas privadas.
- Análisis: área, intersección, buffer y cercanos.
- Exportaciones GeoJSON/KML/Shapefile y proxy WMS con allowlist.

Detalle en [`../docs/gis.md`](../docs/gis.md).

## Analítica (fase 11)

- `/api/v1/analytics/dashboards` y widgets metadata-driven.
- Datos con agregaciones, filtros, bucket temporal y caché por versión.
- Publicación, enlace público y exportaciones CSV/PDF en MinIO.

Detalle en [`../docs/analytics.md`](../docs/analytics.md).

## Calidad

```bash
uv run ruff check .
uv run mypy src/nexo
uv run pytest -q
uv run alembic upgrade head
uv run alembic downgrade -1 && uv run alembic upgrade head
```

Con Docker, sin instalar Python 3.12:

```bash
make docker-check
```

## Estructura

```text
src/nexo/
├── bootstrap/        # app factory, settings, container, logging, errores, middleware
├── shared/           # kernel, DB, health, puertos
├── identity/         # fase 03
├── tenancy/          # fase 02
├── organization/     # fase 04
├── authorization/    # fase 04
├── catalog/          # fase 05
├── records/          # fase 06
├── ingestion/        # fases 07–08
├── governance/       # fase 09
├── gis/              # fase 10
├── analytics/        # fase 11
├── publication/      # fases 12–13
├── notifications/    # fase 14
├── audit/            # fase 15
└── workers/          # Celery
```

Cada módulo tiene `domain/`, `application/` e `infrastructure/`. El composition root es `src/nexo/bootstrap/container.py`.

## Docker

```bash
docker compose up -d --build          # API, worker, beat y migraciones
docker compose -f docker-compose.prod.yml build
```

El compose de producción compila el frontend en `../nexo-frontend` y copia el estático al volumen `nexo_static`; `web` o el gateway lo sirven.

## Convenciones

- Identificadores y tablas en inglés; UI y documentación en español.
- UTC en persistencia.
- Errores RFC 7807.
- `request_id` en logs, errores y respuestas.
- Sin secretos en repositorio ni logs.
