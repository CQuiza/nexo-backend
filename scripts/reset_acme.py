#!/usr/bin/env python3
"""Elimina el tenant ACME y todos sus datos; no toca otros tenants."""

from __future__ import annotations

import asyncio
import os

from sqlalchemy import select, text

from nexo.bootstrap.settings import get_settings
from nexo.shared.application.context import RequestContext
from nexo.shared.infrastructure.db import Database
from nexo.tenancy.infrastructure.models import TenantModel


async def main() -> None:
    if os.environ.get("NEXO_RESET_CONFIRM") not in {"1", "yes", "true"}:
        raise SystemExit("Define NEXO_RESET_CONFIRM=1 para borrar ACME.")
    settings = get_settings()
    database = Database(settings.database_url)
    try:
        async with database.session(
            RequestContext(is_platform_admin=True, actor_label="reset-acme")
        ) as session:
            tenant = (
                await session.execute(select(TenantModel).where(TenantModel.slug == "acme"))
            ).scalar_one_or_none()
            if tenant is not None:
                # El trigger append-only de auditoría impide el SET NULL del
                # borrado en cascada; se desactiva solo durante el reset demo.
                await session.execute(
                    text("ALTER TABLE public.audit_events DISABLE TRIGGER audit_events_append_only")
                )
                try:
                    await session.delete(tenant)
                    await session.flush()
                finally:
                    await session.execute(
                        text(
                            "ALTER TABLE public.audit_events "
                            "ENABLE TRIGGER audit_events_append_only"
                        )
                    )
                print(f"ACME eliminado: {tenant.id}")
            else:
                print("ACME no existe.")
    finally:
        await database.dispose()


if __name__ == "__main__":
    asyncio.run(main())
