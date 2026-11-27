#!/usr/bin/env python3
"""Break-glass: restablece el TOTP del admin de plataforma. Requiere confirmación explícita."""

from __future__ import annotations

import asyncio
import os
import sys

from nexo.bootstrap.settings import get_settings
from nexo.identity.infrastructure.services import IdentityServices
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from nexo.tenancy.infrastructure import models as _tenancy_models  # noqa: F401


async def main() -> int:
    settings = get_settings()
    email = os.environ.get("NEXO_PLATFORM_EMAIL") or settings.platform_admin_email
    reason = os.environ.get(
        "NEXO_RESET_REASON", "Break-glass: platform admin lost TOTP access"
    ).strip()
    if not email:
        print("Define NEXO_PLATFORM_EMAIL o PLATFORM_ADMIN_EMAIL.")
        return 1
    if os.environ.get("NEXO_RESET_CONFIRM") not in {"RESET", email}:
        print("Define NEXO_RESET_CONFIRM=RESET para confirmar el reset break-glass.")
        return 1
    if len(reason) < 10:
        print("Define NEXO_RESET_REASON con al menos 10 caracteres.")
        return 1
    database = Database(settings.database_url)
    try:
        async with database.session(
            RequestContext(is_platform_admin=True, actor_label="cli-break-glass")
        ) as session:
            services = IdentityServices.build(settings)
            await services.auth(session).reset_totp(
                email=email,
                reason=reason,
                request_id="cli-break-glass",
                actor_label="cli-break-glass",
            )
        print(f"TOTP restablecido para {email}. El próximo login pedirá configurarlo.")
        return 0
    finally:
        await database.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
