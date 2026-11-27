from __future__ import annotations

import base64
import hmac
import json
import time
from hashlib import sha256
from uuid import UUID

from nexo.shared.domain.errors import ForbiddenError


def _signature(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), sha256).hexdigest()


def issue_tile_token(secret: str, *, dataset_id: UUID, tenant_id: UUID, ttl_seconds: int) -> str:
    payload = base64.urlsafe_b64encode(
        json.dumps(
            {
                "d": str(dataset_id),
                "t": str(tenant_id),
                "e": int(time.time()) + ttl_seconds,
                "s": "tiles",
            },
            separators=(",", ":"),
        ).encode()
    ).decode("ascii")
    return f"{payload}.{_signature(secret, payload)}"


def verify_tile_token(secret: str, token: str, *, dataset_id: UUID, tenant_id: UUID) -> None:
    if not token or "." not in token:
        raise ForbiddenError("Token de teselas inválido.")
    payload, signature = token.rsplit(".", 1)
    if not hmac.compare_digest(signature, _signature(secret, payload)):
        raise ForbiddenError("Token de teselas inválido.")
    try:
        data = json.loads(base64.urlsafe_b64decode(payload.encode("ascii")))
    except (ValueError, json.JSONDecodeError) as exc:
        raise ForbiddenError("Token de teselas inválido.") from exc
    if data.get("s") != "tiles" or int(data.get("e", 0)) < int(time.time()):
        raise ForbiddenError("Token de teselas expirado.")
    if data.get("d") != str(dataset_id) or data.get("t") != str(tenant_id):
        raise ForbiddenError("Token de teselas de otro tenant.")
