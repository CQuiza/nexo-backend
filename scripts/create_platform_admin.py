#!/usr/bin/env python3
"""Bootstrap del admin de plataforma sin token estático. Requiere acceso al host/DB."""

from __future__ import annotations

import asyncio
import os
import sys
from datetime import UTC, datetime

from nexo.audit.infrastructure.service import AuditService
from nexo.bootstrap.settings import get_settings
from nexo.identity.domain.models import User, UserStatus
from nexo.identity.domain.security import hash_password
from nexo.identity.infrastructure.repositories import SessionRepository, UserRepository
from nexo.shared.application.context import RequestContext
from nexo.shared.domain.ids import uuid7
from nexo.shared.infrastructure.db import Database
from nexo.tenancy.infrastructure import models as _tenancy_models  # noqa: F401


async def main() -> int:
    settings = get_settings()
    email = settings.platform_admin_email
    if settings.platform_admin_password is None:
        print("Define PLATFORM_ADMIN_PASSWORD.")
        return 1
    if os.environ.get("NEXO_BOOTSTRAP_CONFIRM") != "CREATE":
        print("Define NEXO_BOOTSTRAP_CONFIRM=CREATE para confirmar.")
        return 1
    database = Database(settings.database_url)
    try:
        async with database.session(
            RequestContext(is_platform_admin=True, actor_label="cli-bootstrap")
        ) as session:
            users = UserRepository(session)
            user = await users.get_by_email(email)
            password_hash = hash_password(
                settings.platform_admin_password.get_secret_value()
            )
            if user is None:
                user = User(
                    id=uuid7(),
                    email=email,
                    password_hash=password_hash,
                    full_name="Platform Admin",
                    status=UserStatus.ACTIVE,
                    is_platform_admin=True,
                )
                await users.add(user)
            else:
                user.password_hash = password_hash
                user.status = UserStatus.ACTIVE
                user.is_platform_admin = True
                user.totp_enabled = False
                user.totp_secret_encrypted = None
                user.totp_recovery_hashes = []
                user.totp_last_used_step = None
                await users.update(user)
            await SessionRepository(session).revoke_all_for_user(
                user.id, datetime.now(UTC)
            )
            await AuditService(session).record(
                tenant_id=None,
                actor_type="system",
                actor_id=None,
                actor_label="cli-bootstrap",
                action="auth.platform_admin_bootstrapped",
                entity_type="user",
                entity_id=str(user.id),
                after={
                    "target": email,
                    "reason": "platform admin bootstrap/recovery",
                    "sessions_revoked": True,
                },
            )
        print(f"Admin de plataforma listo: {email}. Configura TOTP en el primer login.")
        return 0
    finally:
        await database.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
