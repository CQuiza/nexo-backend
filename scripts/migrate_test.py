#!/usr/bin/env python3
"""Aplica las migraciones a la base de pruebas definida en TEST_DATABASE_URL."""

from __future__ import annotations

import os
import sys

from alembic import command
from alembic.config import Config
from dotenv import dotenv_values

env = dotenv_values(".env")
url = os.environ.get("TEST_DATABASE_URL") or env.get("TEST_DATABASE_URL")
if not url:
    raise SystemExit("TEST_DATABASE_URL no está configurado")
os.environ["ALEMBIC_DATABASE_URL"] = url


def main() -> None:
    target = "head"
    if len(sys.argv) > 1:
        target = sys.argv[1]
        if sys.argv[1] == "roundtrip":
            command.downgrade(Config("alembic.ini"), "base")
            command.upgrade(Config("alembic.ini"), "head")
            print("test database roundtrip ok")
            return
    command.upgrade(Config("alembic.ini"), target)
    print(f"test database migrated to {target}")


if __name__ == "__main__":
    main()
