from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Protocol

import boto3
import pika
from botocore.config import Config

from nexo.bootstrap.settings import Settings
from nexo.shared.infrastructure.db import Database


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str


class HealthCheck(Protocol):
    async def check(self) -> tuple[bool, list[CheckResult]]: ...


class HealthChecker:
    def __init__(
        self, database: Database, settings: Settings, rate_limiter: Any | None = None
    ) -> None:
        self.database = database
        self.settings = settings
        self.rate_limiter = rate_limiter

    async def check(self) -> tuple[bool, list[CheckResult]]:
        checks = [self._check_database(), self._check_rabbitmq(), self._check_minio()]
        if self.rate_limiter is not None:
            checks.append(self._check_redis())
        results = await asyncio.gather(*checks)
        return all(result.ok for result in results), list(results)

    async def _check_redis(self) -> CheckResult:
        if self.rate_limiter is None:
            return CheckResult(name="redis", ok=False, detail="not-configured")
        try:
            await asyncio.wait_for(self.rate_limiter.ping(), timeout=5)
            return CheckResult(name="redis", ok=True, detail="ok")
        except Exception as exc:
            return CheckResult(name="redis", ok=False, detail=type(exc).__name__)

    async def _run(self, name: str, fn: Any) -> CheckResult:
        try:
            await asyncio.wait_for(asyncio.to_thread(fn), timeout=5)
            return CheckResult(name=name, ok=True, detail="ok")
        except Exception as exc:
            return CheckResult(name=name, ok=False, detail=type(exc).__name__)

    async def _check_database(self) -> CheckResult:
        try:
            await asyncio.wait_for(self.database.ping(), timeout=5)
            return CheckResult(name="database", ok=True, detail="ok")
        except Exception as exc:
            return CheckResult(name="database", ok=False, detail=type(exc).__name__)

    async def _check_rabbitmq(self) -> CheckResult:
        return await self._run("rabbitmq", self._rabbitmq_sync)

    async def _check_minio(self) -> CheckResult:
        return await self._run("minio", self._minio_sync)

    def _rabbitmq_sync(self) -> None:
        params = pika.URLParameters(self.settings.rabbitmq_url)
        if not params.virtual_host:
            params.virtual_host = "/"
        params.connection_attempts = 1
        with pika.BlockingConnection(params) as connection:
            connection.close()

    def _minio_sync(self) -> None:
        endpoint = self.settings.minio_endpoint
        scheme = "https" if self.settings.minio_secure else "http"
        client = boto3.client(
            "s3",
            endpoint_url=f"{scheme}://{endpoint}",
            aws_access_key_id=self.settings.minio_access_key.get_secret_value(),
            aws_secret_access_key=self.settings.minio_secret_key.get_secret_value(),
            region_name=self.settings.minio_region,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )
        client.head_bucket(Bucket=self.settings.minio_bucket)
