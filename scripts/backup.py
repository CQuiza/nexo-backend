#!/usr/bin/env python3
"""Backup PostgreSQL a MinIO con retención y cifrado opcional."""

from __future__ import annotations

import gzip
import os
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import boto3
from botocore.config import Config
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
env = {**dotenv_values(ROOT / ".env"), **os.environ}
url = (env.get("DATABASE_URL") or "").replace("postgresql+asyncpg://", "postgresql://")
if not url:
    raise SystemExit("DATABASE_URL no configurado")
bucket = env.get("MINIO_BUCKET", "nexodev")
prefix = env.get("BACKUP_PREFIX", "backups")
retention = int(env.get("BACKUP_RETENTION_DAYS", "30"))
endpoint = env.get("MINIO_ENDPOINT", "127.0.0.1:9000")
secure = env.get("MINIO_SECURE", "false").lower() == "true"
client = boto3.client(
    "s3",
    endpoint_url=f"{'https' if secure else 'http'}://{endpoint}",
    aws_access_key_id=env.get("MINIO_ACCESS_KEY"),
    aws_secret_access_key=env.get("MINIO_SECRET_KEY"),
    region_name=env.get("MINIO_REGION", "us-east-1"),
    config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
)
stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
name = f"{prefix}/nexo-{stamp}.dump.gz"
with tempfile.TemporaryDirectory(prefix="nexo-backup-") as temp:
    dump = Path(temp) / "nexo.dump"
    subprocess.run(["pg_dump", "--format=custom", "--file", str(dump), url], check=True)
    compressed = Path(temp) / "nexo.dump.gz"
    with dump.open("rb") as source, gzip.open(compressed, "wb") as target:
        target.write(source.read())
    upload = compressed
    passphrase = env.get("BACKUP_ENCRYPTION_PASSPHRASE")
    if passphrase:
        encrypted = Path(temp) / "nexo.dump.gz.enc"
        subprocess.run(
            [
                "openssl",
                "enc",
                "-aes-256-cbc",
                "-salt",
                "-pbkdf2",
                "-in",
                str(compressed),
                "-out",
                str(encrypted),
                "-pass",
                "env:BACKUP_ENCRYPTION_PASSPHRASE",
            ],
            check=True,
            env={**os.environ, "BACKUP_ENCRYPTION_PASSPHRASE": passphrase},
        )
        upload = encrypted
        name += ".enc"
    client.upload_file(str(upload), bucket, name)
    print(f"backup uploaded: s3://{bucket}/{name}")
    cutoff = datetime.now(UTC) - timedelta(days=retention)
    response = client.list_objects_v2(Bucket=bucket, Prefix=f"{prefix}/")
    for item in response.get("Contents", []):
        if item["LastModified"] < cutoff:
            client.delete_object(Bucket=bucket, Key=item["Key"])
            print(f"backup expired: {item['Key']}")
    metric = env.get("BACKUP_METRICS_FILE")
    if metric:
        Path(metric).write_text(
            f"nexo_backup_last_success_timestamp_seconds {int(datetime.now(UTC).timestamp())}\n"
        )
