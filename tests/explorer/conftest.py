from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from nexo.bootstrap.app import create_app
from nexo.shared.infrastructure.health import CheckResult
from nexo.tenancy.domain.tenant import Tenant
from tests.db_fixtures import (  # noqa: F401
    app_db,
    clean_db,
    owner_db,
    platform_context,
    provisioner,
)
from tests.organization.helpers import organization_settings


class FakeHealth:
    async def check(self) -> tuple[bool, list[CheckResult]]:
        return True, [CheckResult(name="fake", ok=True, detail="ok")]


@pytest.fixture
def settings():
    return organization_settings()


@pytest.fixture
def app(settings):
    return create_app(settings, health_checker=FakeHealth())


@pytest.fixture
async def api(app) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
async def tenant(request) -> Tenant:
    provision = request.getfixturevalue("provisioner")
    return await provision("acme", domain="acme.localhost", name="ACME Gobierno")
