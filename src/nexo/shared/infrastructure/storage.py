from __future__ import annotations

import io
from pathlib import Path
from typing import Any, BinaryIO, ClassVar, Protocol

import boto3
from botocore.client import Config

from nexo.bootstrap.settings import Settings


class ObjectStorage(Protocol):
    def presigned_put(self, key: str, *, content_type: str, expires_seconds: int) -> str: ...

    def exists(self, key: str) -> bool: ...

    def download_to(self, key: str, destination: Path) -> None: ...

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None: ...

    def upload_fileobj(self, key: str, fileobj: BinaryIO, *, content_type: str) -> None: ...

    def get_bytes(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...


def _endpoint_url(endpoint: str, *, secure: bool) -> str:
    if endpoint.startswith(("http://", "https://")):
        return endpoint
    return f"{'https' if secure else 'http'}://{endpoint}"


class S3Storage:
    def __init__(self, settings: Settings) -> None:
        self.bucket = settings.minio_bucket
        self.client = self._build_client(
            _endpoint_url(settings.minio_endpoint, secure=settings.minio_secure),
            settings,
        )
        public_endpoint = settings.minio_public_endpoint
        self.public_client = (
            self._build_client(
                _endpoint_url(public_endpoint, secure=settings.minio_secure),
                settings,
            )
            if public_endpoint
            else self.client
        )

    @staticmethod
    def _build_client(endpoint_url: str, settings: Settings) -> Any:
        return boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=settings.minio_access_key.get_secret_value(),
            aws_secret_access_key=settings.minio_secret_key.get_secret_value(),
            region_name=settings.minio_region,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    def presigned_put(self, key: str, *, content_type: str, expires_seconds: int) -> str:
        return self.public_client.generate_presigned_url(
            "put_object",
            Params={"Bucket": self.bucket, "Key": key, "ContentType": content_type},
            ExpiresIn=expires_seconds,
        )

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except self.client.exceptions.ClientError:
            return False

    def download_to(self, key: str, destination: Path) -> None:
        with destination.open("wb") as handle:
            self.client.download_fileobj(self.bucket, key, handle)

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self.client.put_object(
            Bucket=self.bucket, Key=key, Body=io.BytesIO(data), ContentType=content_type
        )

    def upload_fileobj(self, key: str, fileobj: BinaryIO, *, content_type: str) -> None:
        self.client.upload_fileobj(
            fileobj,
            self.bucket,
            key,
            ExtraArgs={"ContentType": content_type},
        )

    def get_bytes(self, key: str) -> bytes:
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        return response["Body"].read()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)


class MemoryStorage:
    objects: ClassVar[dict[str, bytes]] = {}

    def presigned_put(self, key: str, *, content_type: str, expires_seconds: int) -> str:
        return f"/api/v1/ingestion/objects/{key}"

    def exists(self, key: str) -> bool:
        return key in self.objects

    def download_to(self, key: str, destination: Path) -> None:
        destination.write_bytes(self.objects[key])

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = data

    def upload_fileobj(self, key: str, fileobj: BinaryIO, *, content_type: str) -> None:
        self.objects[key] = fileobj.read()

    def get_bytes(self, key: str) -> bytes:
        return self.objects[key]

    def delete(self, key: str) -> None:
        self.objects.pop(key, None)

    @classmethod
    def clear(cls) -> None:
        cls.objects.clear()


def build_storage(settings: Settings) -> ObjectStorage:
    if settings.storage_backend == "memory":
        return MemoryStorage()
    return S3Storage(settings)
