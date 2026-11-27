from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import UTC, datetime
from email.utils import format_datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from nexo.bootstrap.settings import Settings
from nexo.catalog.domain.models import Dataset, DatasetVersion
from nexo.catalog.domain.schema import public_record, public_schema
from nexo.catalog.infrastructure.repositories import DatasetRepository, VersionRepository
from nexo.records.infrastructure.models import RecordModel
from nexo.records.infrastructure.query import (
    parse_bbox,
    parse_filters,
    parse_sort,
)
from nexo.records.infrastructure.repositories import RecordRepository
from nexo.shared.domain.errors import NotFoundError, ValidationError
from nexo.shared.domain.pagination import PageParams


class PublicApiService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.datasets = DatasetRepository(session)
        self.versions = VersionRepository(session)
        self.records_repo = RecordRepository(session)

    async def list_datasets(
        self,
        tenant_id: UUID,
        *,
        q: str | None,
        tag: str | None,
        category_id: UUID | None,
        limit: int,
        offset: int,
    ) -> dict[str, Any]:
        rows, total = await self.datasets.list_public(
            tenant_id,
            PageParams(limit=limit, offset=offset, query=q),
            category_id=category_id,
            tag=tag,
        )
        items = [_dataset_card(dataset, version) for dataset, version in rows]
        etag = _hash(
            {
                "tenant": str(tenant_id),
                "q": q,
                "tag": tag,
                "category": str(category_id) if category_id else None,
                "limit": limit,
                "offset": offset,
                "items": [[str(d.id), v.version_number] for d, v in rows],
                "total": total,
            }
        )
        last_modified = _last_modified([dataset for dataset, _version in rows])
        return {
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
            "etag": etag,
            "last_modified": last_modified,
        }

    async def dataset_detail(self, tenant_id: UUID, slug: str) -> dict[str, Any]:
        dataset, version = await self._dataset(tenant_id, slug)
        schema = public_schema(version.schema)
        count, updated = await self._record_stats(tenant_id, dataset.id)
        stamp = updated or version.published_at or dataset.updated_at
        etag = _hash(
            {
                "tenant": str(tenant_id),
                "slug": slug,
                "version": version.id,
                "schema": version.schema_hash,
                "count": count,
            }
        )
        return {
            "id": str(dataset.id),
            "slug": dataset.slug,
            "name": dataset.name,
            "description": dataset.description,
            "license": dataset.license,
            "tags": dataset.tags,
            "dcat": dataset.dcat,
            "visibility": dataset.visibility,
            "updated_at": stamp.isoformat() if stamp else None,
            "version": version.version_number,
            "fields": schema.get("fields", []),
            "record_count": count,
            "distributions": [
                {
                    "format": fmt,
                    "url": f"/api/v1/public-api/datasets/{dataset.slug}/records?format={fmt}",
                    "content_type": content_type,
                }
                for fmt, content_type in (
                    ("csv", "text/csv"),
                    ("geojson", "application/geo+json"),
                )
            ],
            "etag": etag,
            "last_modified": stamp,
        }

    async def records(
        self,
        tenant_id: UUID,
        slug: str,
        *,
        filters: list[str] | None,
        q: str | None,
        bbox: str | None,
        sort: str | None,
        cursor: str | None,
        limit: int,
        fmt: str,
        if_none_match: str | None,
    ) -> tuple[Any, str, str]:
        dataset, version = await self._dataset(tenant_id, slug)
        full_schema = version.schema
        schema = public_schema(full_schema)
        await self.session.execute(text("SET LOCAL statement_timeout = '5000ms'"))
        specs = parse_filters(filters, schema)
        sort_field, direction = parse_sort(sort, schema)
        bbox_value = parse_bbox(bbox)
        items, next_cursor, total = await self.records_repo.list_records(
            tenant_id=tenant_id,
            dataset_id=dataset.id,
            schema=schema,
            filters=specs,
            query=q,
            bbox=bbox_value,
            sort_field=sort_field,
            direction=direction,
            cursor=cursor,
            limit=min(max(limit, 1), 1000),
        )
        etag = _hash(
            {
                "tenant": str(tenant_id),
                "dataset": str(dataset.id),
                "version": str(version.id),
                "filters": sorted(filters or []),
                "q": q,
                "bbox": bbox,
                "sort": sort,
                "cursor": cursor,
                "limit": limit,
                "format": fmt,
            }
        )
        stamp = version.published_at or dataset.updated_at or datetime.now(UTC)
        last_modified = format_datetime(stamp.astimezone(UTC), usegmt=True)
        if if_none_match and if_none_match.strip('"') == etag:
            return None, etag, last_modified
        if fmt == "csv":
            content = _records_csv(full_schema, items)
            return content, etag, last_modified
        if fmt == "geojson":
            content = _records_geojson(full_schema, items)
            return content, etag, last_modified
        if fmt != "json":
            raise ValidationError("Formato no soportado. Usa json, csv o geojson.")
        payload = {
            "items": [_record_item(full_schema, item) for item in items],
            "next_cursor": next_cursor,
            "total": total,
            "dataset": {
                "id": str(dataset.id),
                "slug": dataset.slug,
                "version": version.version_number,
            },
        }
        return payload, etag, last_modified

    async def catalog_jsonld(self, tenant_id: UUID, base_url: str) -> dict[str, Any]:
        rows, _total = await self.datasets.list_public(tenant_id, PageParams(limit=200))
        datasets = []
        for dataset, version in rows:
            schema = public_schema(version.schema)
            datasets.append(
                {
                    "@type": "dcat:Dataset",
                    "@id": f"{base_url}/api/v1/public-api/datasets/{dataset.slug}",
                    "dct:title": dataset.name,
                    "dct:description": dataset.description,
                    "dct:license": dataset.license or None,
                    "dcat:keyword": dataset.tags,
                    "dct:modified": (
                        dataset.updated_at.isoformat() if dataset.updated_at else None
                    ),
                    "dcat:distribution": [
                        {
                            "@type": "dcat:Distribution",
                            "dcat:accessURL": (
                                f"{base_url}/api/v1/public-api/datasets/"
                                f"{dataset.slug}/records?format={fmt}"
                            ),
                            "dcat:mediaType": content_type,
                        }
                        for fmt, content_type in (
                            ("csv", "text/csv"),
                            ("geojson", "application/geo+json"),
                        )
                    ],
                    "nexo:fieldCount": len(schema.get("fields", [])),
                }
            )
        return {
            "@context": {
                "dcat": "http://www.w3.org/ns/dcat#",
                "dct": "http://purl.org/dc/terms/",
                "foaf": "http://xmlns.com/foaf/0.1/",
                "xsd": "http://www.w3.org/2001/XMLSchema#",
                "nexo": "https://nexo.dev/ns#",
            },
            "@type": "dcat:Catalog",
            "@id": f"{base_url}/api/v1/public-api/catalog.jsonld",
            "dct:title": "Catálogo público NEXO",
            "dcat:dataset": datasets,
        }

    async def stats(self, tenant_id: UUID) -> dict[str, Any]:
        rows, total = await self.datasets.list_public(tenant_id, PageParams(limit=200))
        ids = [dataset.id for dataset, _version in rows]
        records = 0
        if ids:
            records = int(
                (
                    await self.session.execute(
                        select(func.count())
                        .select_from(RecordModel)
                        .where(
                            RecordModel.tenant_id == tenant_id,
                            RecordModel.dataset_id.in_(ids),
                            RecordModel.is_deleted.is_(False),
                        )
                    )
                ).scalar_one()
            )
        last = _last_modified([dataset for dataset, _version in rows])
        return {
            "datasets": total,
            "records": records,
            "updated_at": last.isoformat() if last else None,
        }

    async def _dataset(self, tenant_id: UUID, slug: str) -> tuple[Dataset, DatasetVersion]:
        dataset = await self.datasets.get_by_slug(tenant_id, slug)
        if dataset is None or dataset.status != "active" or dataset.visibility != "public":
            raise NotFoundError("Dataset no encontrado.")
        version = await self.versions.published(dataset.id)
        if version is None:
            raise NotFoundError("Dataset no encontrado.")
        return dataset, version

    async def _record_stats(self, tenant_id: UUID, dataset_id: UUID) -> tuple[int, Any]:
        row = (
            await self.session.execute(
                select(func.count(), func.max(RecordModel.updated_at)).where(
                    RecordModel.tenant_id == tenant_id,
                    RecordModel.dataset_id == dataset_id,
                    RecordModel.is_deleted.is_(False),
                )
            )
        ).one()
        return int(row[0] or 0), row[1]


def _hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str, separators=(",", ":")).encode()
    ).hexdigest()


def _last_modified(datasets: list[Dataset]) -> Any:
    values = [dataset.updated_at for dataset in datasets if dataset.updated_at]
    return max(values) if values else None


def _dataset_card(dataset: Dataset, version: DatasetVersion) -> dict[str, Any]:
    schema = public_schema(version.schema)
    return {
        "id": str(dataset.id),
        "slug": dataset.slug,
        "name": dataset.name,
        "description": dataset.description,
        "license": dataset.license,
        "tags": dataset.tags,
        "dcat": dataset.dcat,
        "updated_at": dataset.updated_at.isoformat() if dataset.updated_at else None,
        "version": version.version_number,
        "field_count": len(schema.get("fields", [])),
    }


def _record_item(schema: dict[str, Any], record: Any) -> dict[str, Any]:
    geometry = record.geometry
    public_geo = any(
        field.get("type") == "geo" and field.get("is_public") for field in schema.get("fields", [])
    )
    return {
        "id": str(record.id),
        "record_key": record.record_key,
        "attributes": public_record(record.attributes, schema),
        "geometry": geometry if public_geo else None,
        "updated_at": record.updated_at.isoformat() if record.updated_at else None,
    }


def _records_csv(schema: dict[str, Any], records: list[Any]) -> bytes:
    fields = [
        field
        for field in schema.get("fields", [])
        if field.get("is_public") and field.get("type") != "geo"
    ]
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([field.get("label") or field["name"] for field in fields] + ["geometry"])
    for record in records:
        attributes = public_record(record.attributes, schema)
        writer.writerow(
            [attributes.get(str(field["name"]), "") for field in fields]
            + [json.dumps(record.geometry) if record.geometry else ""]
        )
    return output.getvalue().encode("utf-8")


def _records_geojson(schema: dict[str, Any], records: list[Any]) -> bytes:
    public_geo = any(
        field.get("type") == "geo" and field.get("is_public") for field in schema.get("fields", [])
    )
    features = [
        {
            "type": "Feature",
            "id": str(record.id),
            "geometry": record.geometry if public_geo else None,
            "properties": public_record(record.attributes, schema),
        }
        for record in records
    ]
    return json.dumps(
        {"type": "FeatureCollection", "features": features},
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
