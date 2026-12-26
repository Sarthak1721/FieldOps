"""Tests for CORS — a browser-only control, tested without a browser.

WHY THESE TESTS EXIST AT ALL

245 backend tests passed with no CORS middleware, because curl, httpx and
TestClient all ignore CORS entirely. It is enforced by the BROWSER, not the
server, so a whole test suite can be green while every real page load fails.

That is the gap these close: they replicate exactly what a browser does — send
an Origin header, send a preflight — and assert on the headers that come back.
"""

import pytest
from fastapi.testclient import TestClient

ORIGIN = "http://localhost:5173"
LOGIN = "/api/v1/auth/login"


def test_preflight_is_answered_rather_than_405(client: TestClient) -> None:
    """THE REGRESSION TEST for the actual failure mode.

    Without CORS middleware nothing handles OPTIONS, so FastAPI's router
    rejects the preflight with 405 — the route only allows POST. The browser
    then blocks the request WITHOUT EVER SENDING IT, and reports a missing
    Access-Control-Allow-Origin header, which describes the symptom rather
    than the cause.

    A JSON POST is a "non-simple" request, so a browser ALWAYS preflights it.
    This path runs on every single login.
    """
    response = client.options(
        LOGIN,
        headers={
            "Origin": ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code == 200, (
        f"Preflight returned {response.status_code}. A 405 here means no CORS "
        "middleware is handling OPTIONS, and every browser request will be "
        "blocked before it is sent."
    )
    assert response.headers["access-control-allow-origin"] == ORIGIN


def test_allowed_origin_is_echoed_on_a_real_request(client: TestClient) -> None:
    """The header must be present on the ACTUAL response too, not just the
    preflight. A browser checks both."""
    response = client.get("/api/v1/health", headers={"Origin": ORIGIN})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == ORIGIN


def test_authorization_header_is_permitted(client: TestClient) -> None:
    """Every authenticated request sends Authorization, and a header not
    named in allow_headers is rejected at the preflight — so omitting it
    would let login work and break everything after it."""
    response = client.options(
        "/api/v1/services",
        headers={
            "Origin": ORIGIN,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )

    assert response.status_code == 200
    allowed = response.headers.get("access-control-allow-headers", "").lower()
    assert "authorization" in allowed


@pytest.mark.parametrize("method", ["GET", "POST", "PATCH", "DELETE"])
def test_every_method_the_api_uses_is_allowed(
    client: TestClient, method: str
) -> None:
    """DELETE is the one people forget, and it fails only on the delete
    button — long after everything else looks fine."""
    response = client.options(
        "/api/v1/services/1",
        headers={"Origin": ORIGIN, "Access-Control-Request-Method": method},
    )

    assert response.status_code == 200
    assert method in response.headers.get("access-control-allow-methods", "")


def test_an_unlisted_origin_is_not_echoed(client: TestClient) -> None:
    """THE POINT OF CORS.

    allow_origins is an explicit list, never "*". A wildcard cannot legally
    be combined with credentials, and even without them it would let any page
    on the internet read this API's responses using a visitor's session.

    Starlette omits the header for an unlisted origin rather than returning an
    error — and that absence is exactly what makes the browser block it.
    """
    response = client.get("/api/v1/health", headers={"Origin": "http://evil.example"})

    assert response.headers.get("access-control-allow-origin") != "http://evil.example"


def test_preflight_is_cached(client: TestClient) -> None:
    """Without max-age every non-simple request costs TWO round trips."""
    response = client.options(
        LOGIN,
        headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST"},
    )

    assert int(response.headers.get("access-control-max-age", "0")) > 0


def test_a_request_with_no_origin_gets_no_cors_headers(client: TestClient) -> None:
    """WHY 245 TESTS PASSED WITH NO CORS MIDDLEWARE AT ALL.

    Starlette's CORSMiddleware returns immediately when the request carries no
    Origin header — it does not touch the response in any way. curl, httpx and
    TestClient never send one unless told to, so every existing test ran
    straight past the middleware whether it was installed or not.

    This asserts that mechanism instead of describing it in a comment. It is
    the reason "the suite is green" was never evidence that CORS worked, and
    the reason every other test in this file sets Origin by hand.
    """
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
    assert "access-control-allow-credentials" not in response.headers


def test_an_unlisted_origin_is_rejected_at_the_preflight(client: TestClient) -> None:
    """THE TWO REJECTION PATHS ARE NOT SYMMETRIC.

    A disallowed SIMPLE request gets a normal 200 with the header merely
    absent (see above). A disallowed PREFLIGHT gets 400 with an explanatory
    body, because at that point the request is unambiguously a CORS
    negotiation and nothing else.

    Neither one is enforcement — the browser enforces. But "400 Disallowed
    CORS origin" is a much better thing to find in an access log than a 200
    nobody can account for. Worth knowing which of the two you are looking at
    when you are the one debugging.

    The status is asserted; the body text is not, because it belongs to
    Starlette and would make this test break on a reworded string.
    """
    response = client.options(
        LOGIN,
        headers={
            "Origin": "http://evil.example",
            "Access-Control-Request-Method": "POST",
        },
    )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_credentials_header_on_a_rejected_origin_grants_nothing(
    client: TestClient,
) -> None:
    """SOMETHING THAT LOOKS LIKE A HOLE AND IS NOT.

    Starlette builds Access-Control-Allow-Credentials once at startup and
    applies it to every response BEFORE it checks the origin, so a rejected
    origin still receives `allow-credentials: true`. The response is not
    header-free, which surprises people.

    It grants nothing. A browser requires Access-Control-Allow-ORIGIN to match
    before it will expose a response body at all; allow-credentials only
    qualifies an access that has already been permitted. The gate is ACAO, and
    this header is a modifier on a gate that never opened.

    Pinned here deliberately, for two reasons: so nobody "fixes" it in a hurry
    during a security review, and so that IF Starlette ever changes it, this
    test is how we find out. It asserts a dependency's behaviour on purpose —
    which is usually a smell, and is the right call when the behaviour is
    surprising enough to be worth a paper trail.
    """
    response = client.get("/api/v1/health", headers={"Origin": "http://evil.example"})

    assert "access-control-allow-origin" not in response.headers
    assert response.headers.get("access-control-allow-credentials") == "true"
