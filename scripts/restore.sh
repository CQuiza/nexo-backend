#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python3 scripts/restore.py "${1:?Uso: scripts/restore.sh <key-en-minio> [database-url]}"
