from __future__ import annotations

import pytest

from nexo.connectors.infrastructure.remote import validate_public_url
from nexo.shared.domain.errors import ValidationError


async def test_ssrf_blocks_loopback_metadata_and_non_http() -> None:
    for url in (
        "http://127.0.0.1:5432/",
        "http://[::1]/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/",
        "http://localhost/",
        "http://metadata.google.internal/",
        "file:///etc/passwd",
        "ftp://example.com/data.csv",
    ):
        with pytest.raises(ValidationError):
            await validate_public_url(url)


async def test_ssrf_allows_public_ip_and_dns() -> None:
    await validate_public_url("https://8.8.8.8/data.json")
