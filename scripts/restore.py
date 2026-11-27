#!/usr/bin/env python3
"""Restaura un backup de MinIO en una base limpia."""

from __future__ import annotations

import gzip
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import boto3
from botocore.config import Config
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
env = {**dotenv_values(ROOT / ".env"), **os.environ}
key = sys.argv[1] if len(sys.argv) > 1 else ""
if not key:
    raise SystemExit("Uso: restore.py <key-en-minio> [database-url]")
url = (sys.argv[2] if len(sys.argv) > 2 else env.get("DATABASE_URL", "")).replace(
    "postgresql+asyncpg://", "postgresql://"
)
if not url:
    raise SystemExit("DATABASE_URL no configurado")
bucket = env.get("MINIO_BUCKET", "nexodev")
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
with tempfile.TemporaryDirectory(prefix="nexo-restore-") as temp:
    source = Path(temp) / "backup"
    client.download_file(bucket, key, str(source))
    payload = source
    if key.endswith(".enc"):
        passphrase = env.get("BACKUP_ENCRYPTION_PASSPHRASE")
        if not passphrase:
            raise SystemExit("BACKUP_ENCRYPTION_PASSPHRASE requerido")
        decrypted = Path(temp) / "backup.gz"
        subprocess.run(
            [
                "openssl",
                "enc",
                "-d",
                "-aes-256-cbc",
                "-pbkdf2",
                "-in",
                str(source),
                "-out",
                str(decrypted),
                "-pass",
                "env:BACKUP_ENCRYPTION_PASSPHRASE",
            ],
            check=True,
            env={**os.environ, "BACKUP_ENCRYPTION_PASSPHRASE": passphrase},
        )
        payload = decrypted
    if key.endswith(".gz") or key.endswith(".gz.enc"):
        dump = Path(temp) / "nexo.dump"
        with gzip.open(payload, "rb") as src, dump.open("wb") as dst:
            dst.write(src.read())
        payload = dump
    subprocess.run(
        ["pg_restore", "--clean", "--if-exists", "--no-owner", "--dbname", url, str(payload)],
        check=True,
    )
print(f"restore completed: {key}")
