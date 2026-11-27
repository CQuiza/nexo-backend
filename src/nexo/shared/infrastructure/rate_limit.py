from __future__ import annotations

import json
import time
from dataclasses import dataclass

from redis.asyncio import Redis


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    remaining: int
    reset_at: int


_FIXED_WINDOW = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
return {current, ttl}
"""

_QUOTA = """
local daily = redis.call('INCR', KEYS[1])
if daily == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
local monthly = redis.call('INCR', KEYS[2])
if monthly == 1 then redis.call('EXPIRE', KEYS[2], ARGV[2]) end
if daily > tonumber(ARGV[3]) or monthly > tonumber(ARGV[4]) then
  return 0
end
return 1
"""


class RedisRateLimiter:
    """Rate limit de ventana fija distribuido con Redis/Valkey."""

    def __init__(self, url: str, *, prefix: str = "nexo:rl:") -> None:
        self.prefix = prefix
        self.client = Redis.from_url(url, decode_responses=True)

    def _key(self, key: str) -> str:
        return f"{self.prefix}{key}"

    async def check(self, key: str, limit: int, window_seconds: int) -> RateLimitResult:
        current, ttl = await self.client.eval(
            _FIXED_WINDOW,
            1,
            self._key(key),
            max(1, window_seconds),
        )
        count = int(current)
        remaining = max(0, limit - count)
        reset_at = int(time.time() + max(0, int(ttl)))
        return RateLimitResult(allowed=count <= limit, remaining=remaining, reset_at=reset_at)

    async def allow(self, key: str, limit: int, window_seconds: int) -> bool:
        return (await self.check(key, limit, window_seconds)).allowed

    async def consume_quota(
        self,
        daily_key: str,
        monthly_key: str,
        *,
        daily_limit: int,
        monthly_limit: int,
    ) -> bool:
        # TTL algo mayores que día/mes para cubrir zonas horarias y bordes.
        result = await self.client.eval(
            _QUOTA,
            2,
            self._key(daily_key),
            self._key(monthly_key),
            90_000,
            2_764_800,
            daily_limit,
            monthly_limit,
        )
        return int(result) == 1

    async def clear(self, key: str) -> None:
        await self.client.delete(self._key(key))

    async def ping(self) -> None:
        await self.client.ping()

    async def close(self) -> None:
        await self.client.aclose()


class RedisCache:
    """Caché JSON con TTL para resultados de analítica."""

    def __init__(self, url: str, *, prefix: str = "nexo:cache:") -> None:
        self.prefix = prefix
        self.client = Redis.from_url(url, decode_responses=True)

    def _key(self, key: str) -> str:
        return f"{self.prefix}{key}"

    async def get_json(self, key: str) -> dict | None:
        raw = await self.client.get(self._key(key))
        if raw is None:
            return None
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return value if isinstance(value, dict) else None

    async def set_json(self, key: str, payload: dict, ttl_seconds: int) -> None:
        await self.client.set(
            self._key(key),
            json.dumps(payload, separators=(",", ":"), default=str),
            ex=max(1, ttl_seconds),
        )

    async def delete_prefix(self, prefix: str) -> None:
        batch: list[str] = []
        async for key in self.client.scan_iter(match=self._key(f"{prefix}*"), count=200):
            batch.append(key)
            if len(batch) >= 200:
                await self.client.delete(*batch)
                batch.clear()
        if batch:
            await self.client.delete(*batch)

    async def close(self) -> None:
        await self.client.aclose()
