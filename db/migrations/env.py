"""Run Drishti migrations against its configured PostgreSQL database."""

import asyncio
import selectors
import sys

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import create_async_engine

import db.models  # noqa: F401
from db.core.base import Base
from db.core.settings import DatabaseSettings


VERSION_TABLE = "drishti_alembic_version"


def include_name(name, type_, parent_names):
    # A shared database can contain tables owned by the consuming app.
    return type_ != "table" or name in Base.metadata.tables


def migrate(**connection_options):
    context.configure(
        target_metadata=Base.metadata,
        version_table=VERSION_TABLE,
        include_name=include_name,
        **connection_options,
    )
    with context.begin_transaction():
        context.run_migrations()


async def migrate_online():
    engine = create_async_engine(
        DatabaseSettings().database_url, poolclass=pool.NullPool
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(lambda conn: migrate(connection=conn))
    finally:
        await engine.dispose()


if context.is_offline_mode():
    migrate(
        url=DatabaseSettings().database_url,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
elif sys.platform == "win32":
    asyncio.run(
        migrate_online(),
        loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
    )
else:
    asyncio.run(migrate_online())
