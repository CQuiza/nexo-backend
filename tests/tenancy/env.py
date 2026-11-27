from __future__ import annotations

import os
from pathlib import Path

from dotenv import dotenv_values

_ENV = dotenv_values(Path(__file__).resolve().parents[2] / ".env")


def get_test_env(name: str) -> str:
    return os.environ.get(name) or _ENV.get(name, "")
