"""Tests for the database connection layer.

WHY THIS FILE EXISTS
--------------------
tests/test_readiness.py stubs check_database_connection via
app.dependency_overrides. That is correct for testing the ROUTE — it lets us
assert 200 vs 503 without a database.

But it means the real function was never executed by any test. And the real
function had a bug: it caught only SQLAlchemyError, while a refused TCP
connection surfaces as ConnectionRefusedError (an OSError). With Postgres
stopped, the exception escaped the dependency and FastAPI returned 500
instead of 503 — while all 23 tests stayed green.

The lesson generalises: A STUB PROVES THE CALLER, NEVER THE CALLEE.
Every stubbed boundary needs at least one test somewhere that exercises the
real implementation.

These tests use real sockets, need no Docker, and run in milliseconds.
"""

import asyncio
from collections.abc import Iterator

import pytest

from app.core.config import get_settings
from app.db.session import check_database_connection, get_engine, get_sessionmaker


def _clear_caches() -> None:
    """Drop the memoized settings, engine and session factory.

    All three are @lru_cache'd, so without this a test that changes the
    environment would still get the instance built by an earlier test.
    """
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


@pytest.fixture
def database_at_a_dead_port() -> Iterator[None]:
    """Point the app at a port where nothing is listening.

    Port 1 is privileged and effectively never bound, so the OS refuses the
    connection immediately — no waiting, no flakiness, no Docker.
    """
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("POSTGRES_PORT", "1")
        mp.setenv("DB_HEALTHCHECK_TIMEOUT_SECONDS", "2.0")
        _clear_caches()
        yield
    _clear_caches()


@pytest.fixture
def database_at_an_unresolvable_host() -> Iterator[None]:
    """Point the app at a hostname that cannot resolve.

    `.invalid` is reserved by RFC 2606 precisely so it can never resolve.
    This exercises a DIFFERENT exception family than a refused connection
    (socket.gaierror rather than ConnectionRefusedError), proving the
    handler is not just patched for the one case we happened to hit.
    """
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("POSTGRES_HOST", "no-such-host.invalid")
        mp.setenv("DB_HEALTHCHECK_TIMEOUT_SECONDS", "2.0")
        _clear_caches()
        yield
    _clear_caches()


# --- The contract: returns a bool, never raises -----------------------------


def test_returns_false_when_connection_is_refused(
    database_at_a_dead_port: None,
) -> None:
    """THE REGRESSION TEST.

    Before the fix this did not return False — it raised
    ConnectionRefusedError, which escaped the FastAPI dependency and turned
    a 503 into a 500.
    """
    assert asyncio.run(check_database_connection()) is False


def test_returns_false_when_the_host_cannot_be_resolved(
    database_at_an_unresolvable_host: None,
) -> None:
    """A different failure family must produce the same answer."""
    assert asyncio.run(check_database_connection()) is False


def test_returns_false_when_the_database_hangs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A HUNG database must fail fast, not block the probe.

    Simulated by replacing the ping with a sleep far longer than the
    timeout. Without asyncio.wait_for this test would hang for 10 seconds;
    with it, the probe gives up in 0.1s and reports unhealthy.

    This matters more than it looks: a readiness probe that hangs is worse
    than one that fails, because the load balancer's own timeout fires
    first and it can no longer tell "slow" from "dead".
    """

    async def _never_returns() -> None:
        await asyncio.sleep(10)

    monkeypatch.setenv("DB_HEALTHCHECK_TIMEOUT_SECONDS", "0.1")
    monkeypatch.setattr("app.db.session._ping_database", _never_returns)
    _clear_caches()

    try:
        assert asyncio.run(check_database_connection()) is False
    finally:
        _clear_caches()


def test_never_raises_regardless_of_failure_mode(
    database_at_a_dead_port: None,
) -> None:
    """Make the 'never raises' contract explicit and enforced.

    Callers — including the FastAPI dependency system — depend on this
    absolutely. If someone narrows the except clause in a future refactor,
    this test is what stops it reaching production.
    """
    try:
        result = asyncio.run(check_database_connection())
    except Exception as exc:  # noqa: BLE001 - proving the contract
        pytest.fail(
            f"check_database_connection must never raise, but raised "
            f"{type(exc).__name__}: {exc}"
        )

    assert isinstance(result, bool)
