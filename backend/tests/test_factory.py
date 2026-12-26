"""Tests for the application factory.

These exist to guard PROCESS-LEVEL invariants — the kind of property that,
when it breaks, causes failures in files that have nothing to do with the
change. Those are the most expensive bugs to diagnose, so they get explicit
tests rather than being left to luck.
"""

import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.factory import create_app


def test_create_app_returns_a_fastapi_instance() -> None:
    assert isinstance(create_app(), FastAPI)


def test_create_app_does_not_touch_root_logging_handlers() -> None:
    """THE REGRESSION TEST.

    configure_logging() used to be called from create_app(). It runs
    logging.basicConfig(force=True), which does not merely detach the root
    logger's handlers — it CLOSES them.

    Under pytest that meant the first app built in a session destroyed the
    caplog handler, and every subsequent caplog assertion saw an empty
    string. Three tests in test_db_session.py failed for that reason, having
    nothing to do with logging. They only started failing when a new test
    file sorted alphabetically ahead of them and built an app first.

    A sentinel handler makes the invariant explicit: constructing an
    application must leave root logging exactly as it found it.
    """
    root = logging.getLogger()
    sentinel = logging.NullHandler()
    root.addHandler(sentinel)

    try:
        create_app()
        assert sentinel in root.handlers, (
            "create_app() removed a root logging handler. Logging "
            "configuration belongs in an entrypoint, not in the factory."
        )
    finally:
        root.removeHandler(sentinel)


def test_create_app_can_be_called_repeatedly_without_side_effects() -> None:
    """Building several apps must not accumulate or destroy handlers.

    The test suite builds one app per test in some files, so this is not a
    hypothetical.
    """
    root = logging.getLogger()
    before = list(root.handlers)

    for _ in range(3):
        create_app()

    assert list(root.handlers) == before


def test_a_database_failure_is_still_a_500() -> None:
    """A value the database cannot hold is the client's mistake, and a 422. The
    handler that decides so must not blame the client for ours as well."""
    app = create_app()

    @app.get("/broken")
    async def broken() -> None:
        raise OperationalError("SELECT 1", {}, Exception("connection lost"))

    response = TestClient(app, raise_server_exceptions=False).get("/broken")

    assert response.status_code == 500
    assert "connection lost" not in response.text
