"""Alembic environment — how migrations connect and what they compare against.

Alembic ships a template for this file. Ours differs in four deliberate ways:

  1. the database URL comes from our Settings object, not from alembic.ini,
     so no credential is committed and there is one source of truth;
  2. it runs the ASYNC engine, because our app uses asyncpg;
  3. it imports app.models so Base.metadata is fully populated;
  4. it enables compare_type and compare_server_default so autogenerate
     notices column changes, not just added and dropped tables.
"""

import asyncio

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

# CRITICAL: importing app.models registers every model class in
# Base.metadata. Without this line Alembic sees an EMPTY schema and
# autogenerate produces a migration that DROPS all your tables.
#
# The `noqa: F401` tells ruff the import is intentional despite looking
# unused — it is here purely for its side effect. Never "tidy it away".
import app.models  # noqa: F401
from alembic import context
from app.core.config import get_settings
from app.core.logging import configure_logging_from_file
from app.db.base import Base

# The Config object gives access to alembic.ini.
config = context.config

# Configure Python logging from alembic.ini.
#
# NOT plain fileConfig(). Its disable_existing_loggers default is True, which
# would set disabled=True on every logger not named in alembic.ini — including
# every app.* logger — for the rest of the process. See the docstring on
# configure_logging_from_file for the bug that caused.
if config.config_file_name is not None:
    configure_logging_from_file(config.config_file_name)

# What Alembic diffs the live database against.
target_metadata = Base.metadata


def get_database_url() -> str:
    """Read the connection URL from our Settings, escaped for configparser.

    THE %% IS NOT A TYPO AND IT IS NOT OPTIONAL.

    alembic.ini is parsed by configparser, which treats `%` as the start of
    an interpolation token like %(here)s. Our DSN percent-encodes the
    password (see Settings.sqlalchemy_database_uri), so a password containing
    `@` becomes `%40` — and configparser then explodes with a confusing
    InterpolationSyntaxError that says nothing about passwords.

    Doubling every `%` escapes it. This bug costs people an afternoon,
    because the error message points at the config parser rather than at the
    credential that caused it.
    """
    return get_settings().sqlalchemy_database_uri.replace("%", "%%")


def run_migrations_offline() -> None:
    """Generate SQL without connecting to a database.

    `alembic upgrade head --sql` emits a script instead of executing it.
    This matters in regulated environments where a DBA — not the deploy
    pipeline — applies schema changes, and it is genuinely useful for
    reviewing exactly what a migration will do before it touches production.
    """
    context.configure(
        url=get_settings().sqlalchemy_database_uri,  # no escaping needed here
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Run migrations on an already-open synchronous connection.

    Alembic's migration machinery is synchronous. `run_sync` below hands us a
    sync-style Connection that is really driving the async driver underneath —
    which is why this function is a plain `def`, not `async def`.
    """
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        # Detect changes to column TYPES (String(50) -> String(100)).
        # Off by default, which surprises people: without it, autogenerate
        # silently ignores type changes and your migration is incomplete.
        compare_type=True,
        # Detect changes to server_default values. Also off by default.
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Open an async engine and run the migrations through it."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = get_database_url()

    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        # NullPool: a migration process is short-lived and single-use.
        # Pooling would keep connections open after the work is done, which
        # is pointless here and actively harmful in a deploy job that exits
        # immediately afterwards.
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Entrypoint for the normal case: connect and apply."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
