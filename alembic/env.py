from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from nexo.audit.infrastructure import models as audit_models  # noqa: F401
from nexo.authorization.infrastructure import models as authorization_models  # noqa: F401
from nexo.bootstrap.settings import get_settings
from nexo.catalog.infrastructure import models as catalog_models  # noqa: F401
from nexo.connectors.infrastructure import models as connector_models  # noqa: F401
from nexo.identity.infrastructure import models as identity_models  # noqa: F401
from nexo.ingestion.infrastructure import models as ingestion_models  # noqa: F401
from nexo.records.infrastructure import models as records_models  # noqa: F401
from nexo.shared.infrastructure import models as shared_models  # noqa: F401
from nexo.shared.infrastructure.db import Base
from nexo.tenancy.infrastructure import models as tenancy_models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

settings = get_settings()
url = os.environ.get("ALEMBIC_DATABASE_URL") or settings.database_url
config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    configuration = config.get_section(config.config_ini_section, {})
    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
