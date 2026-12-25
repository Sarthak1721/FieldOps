"""A lock that only one process can hold, kept by Postgres.

WHY NOT A FILE OR A COLUMN

A lock file or an `is_running` column has to be cleaned up by whoever took it,
and a process that is killed never cleans up. The next one then finds a lock
with no owner and has to guess whether that is a crash or somebody working.

An ADVISORY LOCK belongs to a database connection instead. Postgres does
nothing with it except remember who has it, and forget it the moment that
connection closes. However the owner dies, the lock dies with it.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.session import dedicated_connection


class ProcessLock:
    """Held by at most one process at a time."""

    def __init__(self, connection: AsyncConnection, key: int) -> None:
        self._connection = connection
        self._key = key

    async def try_acquire(self) -> bool:
        """Take the lock if it is free. Never waits."""
        acquired = await self._connection.scalar(
            select(func.pg_try_advisory_lock(self._key))
        )
        return bool(acquired)

    async def ensure_held(self) -> None:
        """Raise if the connection has died, because the lock died with it."""
        await self._connection.execute(select(1))


@asynccontextmanager
async def process_lock(key: int) -> AsyncIterator[ProcessLock]:
    """Open a connection to hold the lock on. Leaving the block lets go of it.

    `key` is the lock's name: any number, as long as every process that should
    exclude the others uses the same one.
    """
    async with dedicated_connection() as connection:
        yield ProcessLock(connection, key)
