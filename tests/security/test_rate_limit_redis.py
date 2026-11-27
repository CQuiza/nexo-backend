from __future__ import annotations

import os

import pytest

from nexo.shared.infrastructure.rate_limit import RedisCache, RedisRateLimiter

REDIS_URL = os.environ.get("TEST_REDIS_URL", "")

pytestmark = pytest.mark.skipif(
    not REDIS_URL, reason="Define TEST_REDIS_URL para probar Redis/Valkey."
)


async def test_redis_fixed_window_and_clear() -> None:
    limiter = RedisRateLimiter(REDIS_URL, prefix="nexo:test:rl:")
    try:
        await limiter.clear("unit")
        first = await limiter.check("unit", 2, 60)
        second = await limiter.check("unit", 2, 60)
        third = await limiter.check("unit", 2, 60)
        assert first.allowed is True
        assert second.allowed is True
        assert third.allowed is False
        assert third.remaining == 0
        assert third.reset_at > 0
        await limiter.clear("unit")
        after = await limiter.check("unit", 2, 60)
        assert after.allowed is True
    finally:
        await limiter.close()


async def test_redis_ping() -> None:
    limiter = RedisRateLimiter(REDIS_URL, prefix="nexo:test:rl:")
    try:
        await limiter.ping()
    finally:
        await limiter.close()


async def test_redis_cache_json_and_prefix_delete() -> None:
    cache = RedisCache(REDIS_URL, prefix="nexo:test:cache:")
    try:
        await cache.delete_prefix("unit:")
        await cache.set_json("unit:key", {"value": 1}, 30)
        assert await cache.get_json("unit:key") == {"value": 1}
        await cache.delete_prefix("unit:")
        assert await cache.get_json("unit:key") is None
    finally:
        await cache.close()
