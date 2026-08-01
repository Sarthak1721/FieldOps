"""Shared pytest fixtures.

pytest auto-discovers this file. Any fixture defined here is available to
every test in this directory and below — no imports needed.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture(scope="session")
def client() -> TestClient:
    """An HTTP client wired directly to our app — no network, no server.

    TestClient speaks to the ASGI app in-process. Requests are real
    (routing, validation, dependency injection, serialization all run)
    but there is no socket, so tests are fast and deterministic.

    scope="session" builds the app once for the whole test run instead of
    once per test. Safe here because these tests do not mutate state.
    """
    return TestClient(create_app())
