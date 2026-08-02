"""Tests for the readiness probe.

These are the first tests that exercise a DEPENDENCY OVERRIDE, which is the
most important testing technique in FastAPI. None of them need a running
database — that is the entire point.
"""

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db.session import check_database_connection

# Import the factory, not app.main — see the note in conftest.py.
from app.factory import create_app


@pytest.fixture
def app() -> FastAPI:
    """A fresh app per test, so overrides cannot leak between tests."""
    return create_app()


def _client_with_db_status(app: FastAPI, healthy: bool) -> Iterator[TestClient]:
    """Build a client where the database check returns a FIXED answer.

    `app.dependency_overrides` is a plain dict mapping the original
    dependency callable to a replacement. FastAPI consults it on every
    request, so we can make the database appear healthy or dead without
    Postgres being involved at all.

    This is why the route declared Depends(check_database_connection)
    instead of just calling the function. A direct call would force us to
    monkeypatch module internals — brittle, and it would break the moment
    someone moved the import.
    """
    app.dependency_overrides[check_database_connection] = lambda: healthy
    with TestClient(app) as client:
        yield client
    # Always clean up: a leaked override silently corrupts later tests.
    app.dependency_overrides.clear()


@pytest.fixture
def healthy_client(app: FastAPI) -> Iterator[TestClient]:
    yield from _client_with_db_status(app, healthy=True)


@pytest.fixture
def unhealthy_client(app: FastAPI) -> Iterator[TestClient]:
    yield from _client_with_db_status(app, healthy=False)


# --- Happy path -------------------------------------------------------------


def test_readiness_returns_200_when_database_is_reachable(
    healthy_client: TestClient,
) -> None:
    response = healthy_client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "ready": True,
        "dependencies": [{"name": "postgresql", "healthy": True}],
    }


# --- Failure path -----------------------------------------------------------


def test_readiness_returns_503_when_database_is_unreachable(
    unhealthy_client: TestClient,
) -> None:
    """503, not 500 and not 200.

    This assertion is the whole reason the endpoint exists. A load balancer
    reads the STATUS CODE, not the body — returning 200 with
    {"ready": false} would keep traffic flowing to a broken instance.
    """
    response = unhealthy_client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json()["ready"] is False


def test_readiness_does_not_leak_connection_details(
    unhealthy_client: TestClient,
) -> None:
    """The failure body must not describe our infrastructure.

    Hostnames, ports, usernames and driver errors in a public error
    response are free reconnaissance. Details belong in the logs.
    """
    body = unhealthy_client.get("/api/v1/health/ready").text.lower()

    for leak in ("password", "asyncpg", "5433", "localhost", "traceback"):
        assert leak not in body


# --- Liveness must stay independent of readiness ----------------------------


def test_liveness_stays_200_when_database_is_down(
    unhealthy_client: TestClient,
) -> None:
    """The most important test in this file.

    If /health ever starts depending on Postgres, a brief database blip
    makes every instance look dead, Kubernetes restarts the entire fleet,
    and a recoverable incident becomes a full outage. This test is the
    guard rail that stops someone "helpfully" adding a DB check to the
    liveness probe.
    """
    assert unhealthy_client.get("/api/v1/health").status_code == 200
