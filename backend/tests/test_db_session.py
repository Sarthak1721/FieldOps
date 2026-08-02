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
instead of 503 — while every test stayed green.

The lesson generalises: A STUB PROVES THE CALLER, NEVER THE CALLEE.
Every stubbed boundary needs at least one test somewhere that exercises the
real implementation.

WHY THESE TESTS ASSERT ON LOG OUTPUT
------------------------------------
An earlier version of this file asserted only `is False`. That was too weak.
`except TimeoutError` (the builtin) is dead code on Python 3.10, so a hung
database silently fell through to the generic handler — still returning
False, but logged as ERROR "connectivity check failed" instead of WARNING
"timed out". The return value was right and the diagnosis was wrong, and no
assertion could tell.

When two code paths produce the same return value, the ONLY way to test that
the right one ran is to assert on their side effects. Here that means logs.
"""

import asyncio
import logging
from collections.abc import Iterator

import pytest

from app.core.config import get_settings
from app.db.session import check_database_connection, get_engine, get_sessionmaker

# Substrings that identify which except branch handled the failure.
TIMEOUT_LOG = "timed out"
CONNECTIVITY_LOG = "Database connectivity check failed"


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
    connection — no Docker, no fixtures, a real socket.

    The timeout is set deliberately HIGH (15s) rather than tight. Windows
    takes ~2s to refuse a connection to a closed loopback port, where Linux
    takes microseconds. With a 2s timeout this test would take the TIMEOUT
    branch on Windows and the REFUSAL branch on Linux — testing a different
    code path depending on who ran it. A generous ceiling guarantees the
    refusal always wins, and the log assertions prove which branch fired.
    """
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("POSTGRES_HOST", "127.0.0.1")  # skip dual-stack resolution
        mp.setenv("POSTGRES_PORT", "1")
        mp.setenv("DB_HEALTHCHECK_TIMEOUT_SECONDS", "15.0")
        _clear_caches()
        yield
    _clear_caches()


# --- Fast, platform-independent tests ---------------------------------------


def test_returns_false_for_a_non_sqlalchemy_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """THE REGRESSION TEST for the 500-instead-of-503 bug.

    ConnectionRefusedError is an OSError, NOT a SQLAlchemyError — asyncpg
    raises it while opening the socket, before any DBAPI error exists for
    SQLAlchemy to wrap. The original `except SQLAlchemyError` missed it
    entirely and the exception escaped the FastAPI dependency.

    Raised directly rather than via a real socket so this runs in
    microseconds and behaves identically on every operating system.
    """

    async def _refuse() -> None:
        raise ConnectionRefusedError("simulated: nothing listening")

    monkeypatch.setattr("app.db.session._ping_database", _refuse)
    _clear_caches()

    try:
        with caplog.at_level(logging.DEBUG, logger="app.db.session"):
            assert asyncio.run(check_database_connection()) is False
    finally:
        _clear_caches()

    assert CONNECTIVITY_LOG in caplog.text
    assert TIMEOUT_LOG not in caplog.text


def test_returns_false_when_the_database_hangs(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A HUNG database must fail fast AND be diagnosed correctly.

    Simulated by replacing the ping with a sleep far longer than the
    timeout. Without asyncio.wait_for this would hang for 10 seconds; with
    it, the probe gives up in 0.1s.

    The `TIMEOUT_LOG in caplog.text` assertion is the one that matters. It
    is what catches `except TimeoutError` being written instead of
    `except asyncio.TimeoutError` — a bug that leaves the return value
    correct while destroying the slow-vs-dead distinction in the logs.
    """

    async def _never_returns() -> None:
        await asyncio.sleep(10)

    monkeypatch.setenv("DB_HEALTHCHECK_TIMEOUT_SECONDS", "0.1")
    monkeypatch.setattr("app.db.session._ping_database", _never_returns)
    _clear_caches()

    try:
        with caplog.at_level(logging.DEBUG, logger="app.db.session"):
            assert asyncio.run(check_database_connection()) is False
    finally:
        _clear_caches()

    assert TIMEOUT_LOG in caplog.text
    # A hung database must NOT be reported as a connectivity failure.
    assert CONNECTIVITY_LOG not in caplog.text


# --- Real-socket tests ------------------------------------------------------
# Marked `slow` because they involve genuine OS-level connection attempts.
# Run just the fast suite with:  pytest -m "not slow"


@pytest.mark.slow
def test_returns_false_against_a_real_refused_socket(
    database_at_a_dead_port: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """End-to-end proof through the actual driver and OS network stack.

    The monkeypatched test above proves the handler; this proves the whole
    path — asyncpg, the event loop, and the operating system included.
    """
    with caplog.at_level(logging.DEBUG, logger="app.db.session"):
        assert asyncio.run(check_database_connection()) is False

    # Must be the REFUSAL branch, not the timeout branch. If this flips on a
    # slow machine, the timeout budget is too tight for the platform.
    assert CONNECTIVITY_LOG in caplog.text
    assert TIMEOUT_LOG not in caplog.text


@pytest.mark.slow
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
