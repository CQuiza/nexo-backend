#!/usr/bin/env python3
"""Break-glass de soporte: restablece el TOTP de un miembro de un tenant."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from sqlalchemy import select

from nexo.bootstrap.settings import get_settings
from nexo.identity.infrastructure.services import IdentityServices
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from nexo.tenancy.infrastructure import models as _tenancy_models  # noqa: F401
from nexo.tenancy.infrastructure.models import TenantModel


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant", default=os.environ.get("NEXO_TENANT_SLUG", ""))
    parser.add_argument("--email", default=os.environ.get("NEXO_TENANT_EMAIL", ""))
    parser.add_argument(
        "--reason",
        default=os.environ.get(
            "NEXO_RESET_REASON", "Break-glass: tenant admin lost TOTP access"
        ),
    )
    args = parser.parse_args()
    if not args.tenant or not args.email:
        print("Uso: reset_tenant_totp.py --tenant acme --email admin@... --reason ...")
        return 1
    if os.environ.get("NEXO_RESET_CONFIRM") not in {"RESET", args.email}:
        print("Define NEXO_RESET_CONFIRM=RESET o NEXO_RESET_CONFIRM=<email>.")
        return 1
    if len(args.reason.strip()) < 10:
        print("El motivo debe tener al menos 10 caracteres.")
        return 1
    settings = get_settings()
    database = Database(settings.database_url)
    try:
        async with database.session(
            RequestContext(is_platform_admin=True, actor_label="cli-tenant-break-glass")
        ) as session:
            tenant = (
                await session.execute(
                    select(TenantModel).where(TenantModel.slug == args.tenant)
                )
            ).scalar_one_or_none()
            if tenant is None:
                print("Tenant no encontrado.")
                return 1
            await IdentityServices.build(settings).auth(session).reset_tenant_totp_cli(
                tenant_id=tenant.id,
                email=args.email,
                reason=args.reason.strip(),
                request_id="cli-tenant-break-glass",
            )
        print(f"TOTP restablecido para {args.email} en {args.tenant}.")
        return 0
    finally:
        await database.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
