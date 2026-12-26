"""Database engine, session factory, and the get_db dependency.

This is the ONLY module that knows how to open a database connection.
Everything else asks for a session; nothing else constructs one.
"""

import asyncio
import logging
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

logger = logging.getLogger(__name__)


@lru_cache
def get_engine() -> AsyncEngine:
    """Build (once) the Engine — the connection POOL for the whole process.

    An Engine is expensive: it holds real TCP sockets to Postgres. You
    create exactly one per process and share it. Creating an engine per
    request is the classic mistake that exhausts Postgres' connection limit
    (default 100) and takes the database down for everyone.

    Same @lru_cache trick as get_settings: lazy, so importing this module
    opens no sockets, which keeps imports side-effect free and testable.
    """
    settings = get_settings()

    logger.info("Creating database engine for %s", settings.safe_database_uri)

    return create_async_engine(
        settings.sqlalchemy_database_uri,
        # --- Observability ---
        echo=settings.DB_ECHO,       # log every statement (dev only)
        # --- Pool tuning -------------------------------------------------
        # Opening a Postgres connection costs ~10-50ms (TCP handshake, auth,
        # backend process fork). A pool keeps them open and hands them out,
        # turning that into microseconds.
        pool_size=settings.DB_POOL_SIZE,
        # Burst capacity above pool_size. Total ceiling per process is
        # pool_size + max_overflow. Overflow connections are closed again
        # once returned, so they cost more but absorb traffic spikes.
        max_overflow=settings.DB_MAX_OVERFLOW,
        # How long a request waits for a free connection before failing.
        # Without a timeout, a pool exhaustion incident becomes an infinite
        # hang instead of a clear, alertable error.
        pool_timeout=settings.DB_POOL_TIMEOUT,
        # Proactively discard connections older than this. Cloud load
        # balancers and Postgres' own idle_session_timeout silently kill
        # long-lived connections; recycling avoids handing your app a
        # socket that is already dead.
        pool_recycle=settings.DB_POOL_RECYCLE,
        # Send a cheap liveness check before handing out a pooled
        # connection. Costs one round trip; eliminates the entire class of
        # "server closed the connection unexpectedly" errors after a
        # database restart or failover.
        pool_pre_ping=True,
    )


#: How a session behaves here. THE TESTS USE THIS TOO. With the defaults of
#: SQLAlchemy, theirs would write a pending change down before every query and ours
#: would not, so a service that forgets to flush would pass every test and fail at
#: the first real request.
SESSION_OPTIONS = {
    # Default SQLAlchemy behaviour expires every object after commit, so touching
    # any attribute afterwards fires a fresh SELECT. Under asyncio that lazy reload
    # happens outside an await and raises MissingGreenlet — a baffling error the
    # first time you meet it. Turning expiry off means committed objects stay
    # usable, which is exactly what a request handler needs.
    "expire_on_commit": False,
    # Do not flush pending changes automatically before every query. Autoflush
    # causes surprising, hard-to-trace writes at unexpected moments. We prefer
    # flushes to be explicit and obvious.
    "autoflush": False,
}


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    """Build (once) the factory that produces Sessions.

    Engine vs Session — the distinction people get wrong in interviews:

      ENGINE   long-lived, one per process, thread-safe, owns the pool.
      SESSION  short-lived, one per REQUEST, NOT thread-safe, owns a
               transaction and an identity map of the objects you loaded.

    A Session is SQLAlchemy's Unit of Work: you make changes to Python
    objects, and on commit it works out the minimal set of INSERT/UPDATE/
    DELETE statements, in dependency order, in one transaction.
    """
    return async_sessionmaker(
        bind=get_engine(), class_=AsyncSession, **SESSION_OPTIONS
    )


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: yields one Session per request, then cleans up.

    This is a *generator* dependency. FastAPI runs the code up to `yield`
    before the route handler, hands the yielded value over, then runs the
    code after `yield` once the response has been produced — even if the
    handler raised. That guarantees the connection returns to the pool.

    Transaction policy for this project:
      * this dependency OPENS the session and guarantees rollback + close,
      * the SERVICE layer decides when to COMMIT.

    Why not commit here automatically? Because "when is this business
    operation complete?" is a business question, and business questions
    belong in services. Auto-committing also silently commits partial work
    when a handler returns early.

    The cost of that choice: forget `await session.commit()` in a service
    and your write vanishes with no error. It is the #1 bug in this
    pattern. Mitigation is that commits live in a handful of service
    methods, not scattered across fifty route handlers.
    """
    session_factory = get_sessionmaker()

    # `async with` guarantees session.close() runs no matter what — the
    # connection goes back to the pool even on an unhandled exception.
    async with session_factory() as session:
        try:
            yield session
        except Exception:
            # An uncommitted transaction left open would hold locks and
            # eventually block other queries. Roll back, then re-raise so
            # the error still reaches FastAPI's exception handlers.
            await session.rollback()
            raise


async def _ping_database() -> None:
    """Run the actual probe query. Raises on any failure.

    `SELECT 1` is the standard because it touches no table, needs no
    permissions beyond CONNECT, and cannot be slow.
    """
    async with get_engine().connect() as conn:
        await conn.execute(text("SELECT 1"))


async def check_database_connection() -> bool:
    """Cheapest possible proof that the database is actually reachable.

    CONTRACT: returns a bool. NEVER raises. Callers rely on that absolutely.

    Note this bypasses the repository layer, and that is deliberate: this is
    an INFRASTRUCTURE probe, not a business query. It reads no domain data,
    so there is no business logic to belong to a service. Layering rules
    exist to protect business logic; they do not apply to a health check
    asking "is the socket alive?".

    --- Why `except Exception` and not a narrow tuple -----------------------
    The first version of this caught only SQLAlchemyError. That was wrong,
    and it produced a real bug: with Postgres stopped, asyncpg raises the
    OS-level ConnectionRefusedError while opening the socket — BEFORE any
    DBAPI error exists for SQLAlchemy to wrap. Nothing caught it, the
    exception escaped the FastAPI dependency, and the readiness endpoint
    returned 500 instead of 503.

    The tempting fix is `except (SQLAlchemyError, OSError)`. Resist it. That
    is still an enumeration, and the list is longer than it looks: DNS
    failure (socket.gaierror), TLS negotiation errors, asyncio.TimeoutError,
    driver-level asyncpg exceptions that never reach SQLAlchemy. Every
    entry you forget is another 500 in production.

    Narrow `except` clauses are the right default, because swallowing an
    unexpected error hides bugs. But that rule assumes the caller can do
    something sensible with the exception. Here it cannot: this function's
    entire purpose is to answer one yes/no question, and EVERY possible
    failure means the same thing — "no". A function whose documented
    contract is "never raises" is one of the few legitimate homes for a
    broad except.

    Two things make it safe rather than sloppy:
      * logger.exception() records the full traceback, so nothing is
        actually swallowed — it is redirected, not discarded.
      * asyncio.CancelledError inherits from BaseException (Python 3.8+),
        not Exception, so shutdown and client-disconnect cancellation still
        propagate correctly. Catching Exception here does NOT break
        cancellation. Using `except BaseException` would.

    --- Why the timeout ----------------------------------------------------
    A refused connection fails in milliseconds. A HUNG database does not:
    it can block until pool_timeout (30s) expires. A readiness probe that
    hangs for 30 seconds is worse than one that fails, because the load
    balancer's own probe times out first and it can no longer distinguish
    "slow" from "dead". Bound the wait explicitly.
    """
    settings = get_settings()

    try:
        await asyncio.wait_for(
            _ping_database(),
            timeout=settings.DB_HEALTHCHECK_TIMEOUT_SECONDS,
        )
        return True
    except asyncio.TimeoutError:
        # MUST be asyncio.TimeoutError, NOT the builtin TimeoutError.
        #
        # They are the same class only from Python 3.11 onward. On 3.10 —
        # which this project runs — they are unrelated:
        #
        #   builtin TimeoutError  -> TimeoutError, OSError, Exception
        #   asyncio.TimeoutError  -> TimeoutError, Exception
        #
        # Two different classes with the same __name__. `except TimeoutError`
        # is therefore DEAD CODE on 3.10: asyncio.wait_for's timeout falls
        # straight through to the generic handler below, and a hung database
        # gets logged as ERROR "connectivity check failed" instead of
        # WARNING "timed out" — silently destroying the slow-vs-dead
        # distinction this branch exists to preserve.
        #
        # asyncio.wait_for raises asyncio.TimeoutError on every supported
        # version, so naming it explicitly is correct everywhere.
        #
        # Logged at WARNING, not ERROR: "the database is slow" and "the
        # database is unreachable" are different incidents needing different
        # responses, and your alerting should be able to tell them apart.
        logger.warning(
            "Database health check timed out after %.1fs",
            settings.DB_HEALTHCHECK_TIMEOUT_SECONDS,
        )
        return False
    except Exception:
        # Full traceback to OUR logs; a plain bool to the caller.
        # The endpoint must never leak connection details to a client.
        logger.exception("Database connectivity check failed")
        return False


@asynccontextmanager
async def dedicated_connection() -> AsyncIterator[AsyncConnection]:
    """One connection outside the pool, really closed at the end of the block.

    For state that belongs to a connection, such as an advisory lock. "Closing"
    a pooled connection only hands it back, still open and still holding the
    lock, so the process would end up locked out by itself.

    AUTOCOMMIT because this can stay open for days, and an open transaction
    that old stops Postgres cleaning up dead rows in every table.
    """
    engine = create_async_engine(
        get_settings().sqlalchemy_database_uri,
        poolclass=NullPool,
        isolation_level="AUTOCOMMIT",
    )
    try:
        async with engine.connect() as connection:
            yield connection
    finally:
        await engine.dispose()


async def dispose_engine() -> None:
    """Close every pooled connection. Called on application shutdown.

    Without this, shutting down leaves connections open until Postgres
    times them out. During a rolling deploy that means the old and new
    versions of your app compete for the connection limit.
    """
    engine = get_engine()
    await engine.dispose()
    logger.info("Database engine disposed")
