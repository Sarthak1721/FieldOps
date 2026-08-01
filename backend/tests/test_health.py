"""Tests for the health endpoint.

Naming convention: test_<what>_<condition>_<expected outcome>.
A failing test name should tell you what broke without opening the file.
"""

from fastapi.testclient import TestClient


def test_health_returns_200(client: TestClient) -> None:
    """The endpoint responds successfully."""
    response = client.get("/api/v1/health")
    assert response.status_code == 200


def test_health_returns_expected_body(client: TestClient) -> None:
    """The response body matches the documented contract."""
    body = client.get("/api/v1/health").json()

    assert body["status"] == "ok"
    assert body["service"] == "FieldOps AI"
    # Exactly these four keys — catches accidentally leaking new fields.
    assert set(body) == {"status", "service", "environment", "version"}


def test_unknown_route_returns_404(client: TestClient) -> None:
    """Undefined routes 404 rather than erroring. Tests the negative path too."""
    assert client.get("/api/v1/does-not-exist").status_code == 404
