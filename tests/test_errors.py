from __future__ import annotations

from httpx import AsyncClient


async def test_domain_error_rfc7807(client: AsyncClient) -> None:
    response = await client.get("/_debug/error")
    assert response.status_code == 418
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["title"] == "Error de prueba"
    assert body["request_id"]
    assert body["instance"] == "/_debug/error"


async def test_validation_error_rfc7807(client: AsyncClient) -> None:
    response = await client.get("/_debug/validate", params={"value": "no-es-entero"})
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["errors"][0]["field"] == "value"


async def test_not_found_rfc7807(client: AsyncClient) -> None:
    response = await client.get("/ruta-inexistente")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
