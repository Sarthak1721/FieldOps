"""Shared pytest fixtures.

pytest auto-discovers this file. Any fixture defined here is available to
every test in this directory and below — no imports needed.
"""

import asyncio
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings

# Import the FACTORY, never app.main. Importing app.main executes
# `app = create_app()` at module scope, which reads .env before any fixture
# has run — and that is precisely the leakage this file exists to prevent.
from app.factory import create_app

BACKEND_DIR = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Hermetic test environment.
#
# THE PROBLEM THIS SOLVES
# Settings reads backend/.env. Without this fixture, the test suite's result
# depends on whatever is in the developer's personal .env file — so a test can
# be green on one machine, red on another, with no code change between them.
#
# THE FIX
# Set every relevant variable as a real OS environment variable before any
# Settings object is constructed. OS env vars outrank the .env file, so the
# suite now runs identically on every machine and in CI.
#
# Note POSTGRES_DB: tests use a SEPARATE database, `fieldops_test`. Sharing
# the development database would mean a test run wipes whatever you were
# working on, and would make tests depend on data you happened to create by
# hand. Test data must be disposable and test runs must be repeatable.
# ---------------------------------------------------------------------------
TEST_ENVIRONMENT = {
    "ENVIRONMENT": "test",
    "DEBUG": "false",
    "LOG_LEVEL": "WARNING",       # keep test output readable
    "PROJECT_NAME": "FieldOps AI",
    "APP_VERSION": "0.1.0",
    "API_V1_PREFIX": "/api/v1",
    # Real credentials from docker-compose, but a DIFFERENT database.
    "POSTGRES_USER": "fieldops",
    "POSTGRES_PASSWORD": "fieldops_dev_password",
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_PORT": "5433",
    "POSTGRES_DB": "fieldops_test",
    "DB_ECHO": "false",
    "DB_POOL_SIZE": "5",
    "DB_MAX_OVERFLOW": "10",
    "DB_POOL_TIMEOUT": "30",
    "DB_POOL_RECYCLE": "1800",
    "DB_HEALTHCHECK_TIMEOUT_SECONDS": "5.0",
    # Auth. A fixed test secret so tokens are reproducible across runs.
    "JWT_SECRET_KEY": "test-only-secret-not-used-anywhere-real",
    "ACCESS_TOKEN_EXPIRE_MINUTES": "15",
    "REFRESH_TOKEN_EXPIRE_DAYS": "7",
    # 4 rounds, NOT 12. bcrypt at cost 12 takes ~250ms per hash; a suite that
    # creates users in dozens of fixtures would spend most of its time
    # hashing. Cost 4 is ~2ms.
    #
    # This is safe ONLY because a validator in Settings refuses to start with
    # BCRYPT_ROUNDS < 12 in production. Weakening a security control for test
    # speed is fine; weakening it with nothing stopping it reaching production
    # is how test config becomes a breach.
    "BCRYPT_ROUNDS": "4",
}


@pytest.fixture(scope="session", autouse=True)
def hermetic_settings() -> Iterator[None]:
    """Pin the environment for the whole test session.

    autouse=True means every test gets this whether it asks for it or not.
    Correct here: isolation is not opt-in. A test that forgets to request it
    would silently become environment-dependent again.

    get_settings.cache_clear() is essential. @lru_cache means the FIRST call
    wins forever — if anything constructed a Settings before we patched the
    environment, the cache would still hold the un-patched instance.
    """
    with pytest.MonkeyPatch.context() as mp:
        for key, value in TEST_ENVIRONMENT.items():
            mp.setenv(key, value)

        get_settings.cache_clear()
        yield

    get_settings.cache_clear()


@pytest.fixture(scope="session")
def client(hermetic_settings: None) -> TestClient:
    """A synchronous client for endpoints that touch NO database.

    Used by the health, info and readiness tests. Fast, needs no Postgres.

    The explicit `hermetic_settings` parameter is not decoration — it forces
    fixture ORDERING. Without it, pytest could build the app before the
    environment is patched, and create_app() would bake in the wrong config.
    """
    return TestClient(create_app())


# ---------------------------------------------------------------------------
# Database-backed test infrastructure.
#
# Everything below requires Postgres to be running. Tests that use it are
# marked `integration`, so `pytest -m "not integration"` still works with no
# Docker at all.
# ---------------------------------------------------------------------------


def _admin_url() -> str:
    """A DSN pointing at the built-in `postgres` database.

    You cannot CREATE DATABASE while connected to the database you are
    creating, so we connect somewhere else to do it.
    """
    settings = get_settings()
    password = settings.POSTGRES_PASSWORD.get_secret_value()
    return (
        f"postgresql+asyncpg://{settings.POSTGRES_USER}:{password}"
        f"@{settings.POSTGRES_HOST}:{settings.POSTGRES_PORT}/postgres"
    )


async def _ensure_test_database_exists() -> None:
    """Create `fieldops_test` if it is not already there.

    isolation_level="AUTOCOMMIT" is REQUIRED and not a style choice: Postgres
    refuses to run CREATE DATABASE inside a transaction block, and SQLAlchemy
    opens one implicitly for every connection. AUTOCOMMIT turns that off.

    Same restriction applies to DROP DATABASE, CREATE INDEX CONCURRENTLY and
    (historically) ALTER TYPE ... ADD VALUE. Worth recognising the family.
    """
    engine = create_async_engine(_admin_url(), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            exists = await conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": get_settings().POSTGRES_DB},
            )
            if not exists:
                # Identifier cannot be a bound parameter — DDL does not accept
                # them. The value comes from OUR config, never from user
                # input, so interpolation is safe here. It would NOT be if a
                # request could influence the name.
                await conn.execute(
                    text(f'CREATE DATABASE "{get_settings().POSTGRES_DB}"')
                )
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def test_database(hermetic_settings: None) -> None:
    """Create the test database and bring it to the latest schema.

    Migrations are applied with Alembic, NOT Base.metadata.create_all().

    That is deliberate and it is the whole point: create_all() would build the
    schema straight from the models, so your tests would pass against a schema
    your migrations have never produced. Running the real migrations means the
    test suite also proves the migrations work — the exact thing that breaks a
    production deploy at 2am.
    """
    asyncio.run(_ensure_test_database_exists())

    # Imported here rather than at module scope: alembic is only needed by
    # this fixture, and importing it eagerly would slow down `-m "not
    # integration"` runs for no reason.
    from alembic import command
    from alembic.config import Config

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    # env.py reads the URL from Settings, which the hermetic fixture has
    # already pointed at fieldops_test.
    command.upgrade(config, "head")


@pytest_asyncio.fixture
async def db_session(test_database: None) -> AsyncIterator[AsyncSession]:
    """A session whose every write is rolled back when the test ends.

    THE PATTERN, and it is worth understanding properly:

        connection = await engine.connect()      open a connection
        transaction = await connection.begin()   start an OUTER transaction
        session = AsyncSession(bind=connection)  session runs INSIDE it
        yield session                            the test does its work
        await transaction.rollback()             everything vanishes

    `join_transaction_mode="create_savepoint"` is what makes this survive
    application code that calls commit(). Our AssetService commits — it must,
    that is its job. Without this setting that commit would end the outer
    transaction and the data would persist into the next test. With it, each
    session.commit() releases a SAVEPOINT instead, leaving the outer
    transaction open and still fully reversible.

    Result: perfect isolation, no truncation between tests, and it is fast —
    a rollback is cheaper than deleting rows.
    """
    settings = get_settings()

    # NullPool: each test gets its own connection and hands it straight back.
    # Pooling across tests would leak state and complicate the rollback.
    engine = create_async_engine(
        settings.sqlalchemy_database_uri, poolclass=NullPool
    )

    connection = await engine.connect()
    transaction = await connection.begin()
    session = AsyncSession(
        bind=connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    try:
        yield session
    finally:
        await session.close()
        if transaction.is_active:
            await transaction.rollback()
        await connection.close()
        await engine.dispose()


@pytest_asyncio.fixture
async def api_client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    """An async HTTP client whose requests use the rolled-back session.

    httpx.AsyncClient + ASGITransport, not TestClient. TestClient is
    synchronous and drives the app on its OWN event loop, so an AsyncSession
    created in the test's loop cannot be shared with it. Keeping everything in
    one loop avoids an entire category of baffling async errors.

    The get_db override is what wires the API to the test transaction: the
    route, the service and the repository all end up using the very session
    this fixture will roll back.
    """
    app = create_app()

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    # Import here to avoid a circular import at module load.
    from app.db.session import get_db

    app.dependency_overrides[get_db] = _override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client

    # A leaked override silently corrupts later tests, and that bug is
    # horrible to find because it surfaces in an unrelated file.
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Authentication helpers
# ---------------------------------------------------------------------------


async def register_and_login(
    client: AsyncClient,
    *,
    email: str = "tech@example.com",
    password: str = "correct-horse-battery",
    role: str = "technician",
    full_name: str = "Test Technician",
) -> dict[str, str]:
    """Create a user and return their token pair.

    A plain async function rather than a fixture, because tests need SEVERAL
    users with different roles and a fixture would force one per test.
    """
    await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "role": role,
            "full_name": full_name,
        },
    )
    response = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    return response.json()


def auth_header(access_token: str) -> dict[str, str]:
    """Build the Authorization header.

    The literal string "Bearer " with one trailing space is part of RFC 6750.
    Getting the case or the spacing wrong produces a 401 that looks like a
    token problem and is not — a genuinely annoying hour to debug.
    """
    return {"Authorization": f"Bearer {access_token}"}
