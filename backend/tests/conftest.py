"""Shared pytest fixtures.

pytest auto-discovers this file. Any fixture defined here is available to
every test in this directory and below — no imports needed.
"""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings

# Import the FACTORY, never app.main. Importing app.main executes
# `app = create_app()` at module scope, which reads .env before any fixture
# has run — and that is precisely the leakage this file exists to prevent.
from app.factory import create_app

# ---------------------------------------------------------------------------
# Hermetic test environment.
#
# THE PROBLEM THIS SOLVES
# Settings reads backend/.env. Without this fixture, the test suite's result
# depends on whatever is in the developer's personal .env file — so a test can
# be green on one machine, red on another, with no code change between them.
# That is the worst kind of failure: nondeterministic and unattributable.
#
# We saw it for real: adding DB_ECHO=true to .env broke a Settings test that
# had nothing to do with SQL echo.
#
# THE FIX
# Set every relevant variable as a real OS environment variable before any
# Settings object is constructed. OS env vars outrank the .env file, so the
# suite now runs identically on every machine and in CI.
#
# Keep this dict explicit rather than clever. Reading it should tell you
# exactly what world the tests believe they are in.
# ---------------------------------------------------------------------------
TEST_ENVIRONMENT = {
    "ENVIRONMENT": "test",
    "DEBUG": "false",
    "LOG_LEVEL": "WARNING",       # keep test output readable
    "PROJECT_NAME": "FieldOps AI",
    "APP_VERSION": "0.1.0",
    "API_V1_PREFIX": "/api/v1",
    # Database: tests must never touch the real dev database, and must never
    # depend on it being up. Nothing here opens a connection — get_engine()
    # is lazy — but the DSN still has to be constructible.
    "POSTGRES_USER": "fieldops_test",
    "POSTGRES_PASSWORD": "fieldops_test_password",
    "POSTGRES_HOST": "localhost",
    "POSTGRES_PORT": "5433",
    "POSTGRES_DB": "fieldops_test",
    "DB_ECHO": "false",
    "DB_POOL_SIZE": "5",
    "DB_MAX_OVERFLOW": "10",
    "DB_POOL_TIMEOUT": "30",
    "DB_POOL_RECYCLE": "1800",
}


@pytest.fixture(scope="session", autouse=True)
def hermetic_settings() -> Iterator[None]:
    """Pin the environment for the whole test session.

    autouse=True means every test gets this whether it asks for it or not.
    Correct here: isolation is not opt-in. A test that forgets to request it
    would silently become environment-dependent again.

    get_settings.cache_clear() is essential. @lru_cache means the FIRST call
    wins forever — if anything constructed a Settings before we patched the
    environment, the cache would still hold the un-patched instance. We clear
    before (so the next call re-reads) and after (so we leave no residue).
    """
    with pytest.MonkeyPatch.context() as mp:
        for key, value in TEST_ENVIRONMENT.items():
            mp.setenv(key, value)

        get_settings.cache_clear()
        yield

    # MonkeyPatch.context() restores the real environment on exit; clear the
    # cache again so nothing outside the suite inherits test settings.
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def client(hermetic_settings: None) -> TestClient:
    """An HTTP client wired directly to our app — no network, no server.

    TestClient speaks to the ASGI app in-process. Requests are real
    (routing, validation, dependency injection, serialization all run)
    but there is no socket, so tests are fast and deterministic.

    The explicit `hermetic_settings` parameter is not decoration — it forces
    fixture ORDERING. Without it, pytest could build the app before the
    environment is patched, and create_app() would bake in the wrong config.

    scope="session" builds the app once for the whole test run instead of
    once per test. Safe here because these tests do not mutate state.
    """
    return TestClient(create_app())
