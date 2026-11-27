from __future__ import annotations

import pytest

from nexo.shared.domain.errors import PayloadTooLargeError, QuotaExceededError
from nexo.tenancy.application.quotas import QuotaService
from nexo.tenancy.domain.tenant import TenantLimits, TenantUsage


def test_dataset_quota_allows_and_blocks() -> None:
    service = QuotaService()
    limits = TenantLimits(max_datasets=2)
    usage = TenantUsage(datasets=1)

    decision = service.check(limits, usage, "datasets", 1)
    assert decision.allowed

    with pytest.raises(QuotaExceededError):
        service.check(limits, usage, "datasets", 2)


def test_api_rpm_quota() -> None:
    service = QuotaService()
    limits = TenantLimits(max_api_rpm=10)
    usage = TenantUsage(api_rpm=9)
    with pytest.raises(QuotaExceededError):
        service.check(limits, usage, "api_rpm", 2)


def test_upload_quota_is_413() -> None:
    service = QuotaService()
    limits = TenantLimits(max_upload_bytes=100)
    with pytest.raises(PayloadTooLargeError):
        service.check(limits, TenantUsage(), "upload_bytes", 101)


def test_unknown_resource_is_rejected() -> None:
    service = QuotaService()
    with pytest.raises(ValueError):
        service.check(TenantLimits(), TenantUsage(), "unknown", 1)
