from __future__ import annotations

from httpx import AsyncClient


async def test_request_id_generated(client: AsyncClient) -> None:
    response = await client.get("/health/live")
    assert "x-request-id" in response.headers
    assert len(response.headers["x-request-id"]) >= 16


async def test_request_id_echoed(client: AsyncClient) -> None:
    response = await client.get("/health/live", headers={"X-Request-ID": "abc-123"})
    assert response.headers["x-request-id"] == "abc-123"


async def test_request_id_invalid_replaced(client: AsyncClient) -> None:
    response = await client.get("/health/live", headers={"X-Request-ID": "bad value!"})
    assert response.headers["x-request-id"] != "bad value!"


async def test_security_headers(client: AsyncClient) -> None:
    response = await client.get("/health/live")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
