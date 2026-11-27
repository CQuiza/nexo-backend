from __future__ import annotations

import secrets
import time
from uuid import UUID


def uuid7() -> UUID:
    """Genera un UUID v7: timestamp de 48 bits + aleatoriedad."""
    timestamp_ms = int(time.time() * 1000) & 0xFFFFFFFFFFFF
    rand_a = secrets.randbits(12)
    rand_b = secrets.randbits(62)
    value = timestamp_ms << 80
    value |= 0x7 << 76
    value |= rand_a << 64
    value |= 0b10 << 62
    value |= rand_b
    return UUID(int=value)
