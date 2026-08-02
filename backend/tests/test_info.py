"""Tests for the service-info endpoint."""

import platform

from fastapi.testclient import TestClient


def test_info_returns_200(client: TestClient) -> None:
    assert client.get("/api/v1/info").status_code == 200


def test_info_returns_exact_contract(client: TestClient) -> None:
    """Lock the response shape.

    Comparing the whole key set (not individual fields) is what catches an
    ACCIDENTALLY ADDED field. Asserting `body["version"] == "0.1.0"` four
    times would still pass if someone leaked `db_password` into the schema.
    """
    body = client.get("/api/v1/info").json()

    assert set(body) == {
        "service",
        "version",
        "environment",
        "python_version",
        "docs_enabled",
    }


def test_info_reports_real_runtime_values(client: TestClient) -> None:
    """The values are real, not placeholders."""
    body = client.get("/api/v1/info").json()

    assert body["service"] == "FieldOps AI"
    assert body["python_version"] == platform.python_version()
    # Outside production the docs UI is served, so this must be true.
    assert body["docs_enabled"] is True


def test_info_version_matches_health_version(client: TestClient) -> None:
    """Both endpoints read the SAME source of truth.

    This is the regression test for the DRY fix. If someone reintroduces a
    hardcoded version string in either route, this test goes red.
    """
    health_version = client.get("/api/v1/health").json()["version"]
    info_version = client.get("/api/v1/info").json()["version"]

    assert health_version == info_version
