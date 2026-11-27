from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from nexo.bootstrap.app import create_app
from nexo.shared.infrastructure.health import CheckResult
from tests.helpers import make_settings


class FakeHealth:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok

    async def check(self) -> tuple[bool, list[CheckResult]]:
        return self.ok, [
            CheckResult(name="database", ok=self.ok, detail="ok" if self.ok else "error"),
            CheckResult(name="rabbitmq", ok=True, detail="ok"),
            CheckResult(name="minio", ok=True, detail="ok"),
        ]


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    app = create_app(make_settings(), health_checker=FakeHealth())
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


@pytest.fixture
async def degraded_client() -> AsyncIterator[AsyncClient]:
    app = create_app(make_settings(), health_checker=FakeHealth(ok=False))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client
