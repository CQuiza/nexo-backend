from __future__ import annotations

from httpx import AsyncClient


async def test_openapi(client: AsyncClient) -> None:
    response = await client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    assert spec["info"]["title"] == "NEXO API"
    assert "/health/live" in spec["paths"]
    assert "/health/ready" in spec["paths"]
