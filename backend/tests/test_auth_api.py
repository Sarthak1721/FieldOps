"""End-to-end tests for the authentication endpoints.

Real Postgres, real hashing, real tokens. Marked `integration`.
"""

import jwt
import pytest
from httpx import AsyncClient

from tests.conftest import auth_header, register_and_login

pytestmark = pytest.mark.integration

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
REFRESH = "/api/v1/auth/refresh"
ME = "/api/v1/auth/me"

EMAIL = "tech@example.com"
PASSWORD = "correct-horse-battery"


def credentials(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "email": EMAIL,
        "password": PASSWORD,
        "full_name": "Test Technician",
    }
    body.update(overrides)
    return body


# --- Registration -----------------------------------------------------------


async def test_register_returns_201_without_the_password(
    api_client: AsyncClient,
) -> None:
    """THE MOST IMPORTANT ASSERTION IN THIS FILE.

    Neither the password nor its hash may appear in a response. UserRead
    declares no password_hash field, so FastAPI strips it even though the
    service returns the full ORM object — the safety does not depend on the
    handler being careful.
    """
    response = await api_client.post(REGISTER, json=credentials())

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == EMAIL
    assert "password" not in body
    assert "password_hash" not in body
    assert PASSWORD not in response.text


async def test_register_defaults_to_the_least_privileged_role(
    api_client: AsyncClient,
) -> None:
    """Security defaults must fail CLOSED.

    Omit the role and you get a technician, never an admin.
    """
    response = await api_client.post(REGISTER, json=credentials())

    assert response.json()["role"] == "technician"


async def test_register_normalises_email_case(api_client: AsyncClient) -> None:
    """'Sam@x.com' and 'sam@x.com' are the same mailbox.

    Treating them as two accounts is a support burden and an
    account-takeover vector.
    """
    response = await api_client.post(
        REGISTER, json=credentials(email="  TECH@Example.COM  ")
    )

    assert response.json()["email"] == EMAIL


async def test_register_rejects_a_duplicate_email_with_409(
    api_client: AsyncClient,
) -> None:
    await api_client.post(REGISTER, json=credentials())

    response = await api_client.post(REGISTER, json=credentials())

    assert response.status_code == 409
    assert response.json()["error"]["details"]["field"] == "email"


def rejected_fields(response: object) -> set[str]:
    """Which fields a 422 actually complained about.

    WHY THIS HELPER EXISTS — a real lesson, learned the hard way.

    These two tests originally asserted only `status_code == 422`. Every base
    address used `@fieldops.test`, and `.test` is an RFC 2606 reserved TLD
    that email-validator rejects. So both tests got their 422 from the EMAIL
    DOMAIN, not from the thing they claimed to test — and would have passed
    even if the password rule had been deleted entirely.

    A test that asserts a status code alone cannot tell you WHY that status
    came back. When several rules could produce the same response, assert on
    the detail that distinguishes them.
    """
    return {detail["field"] for detail in response.json()["error"]["details"]}


async def test_register_rejects_a_short_password(api_client: AsyncClient) -> None:
    """The 422 must be about the PASSWORD, not incidentally about something else."""
    response = await api_client.post(REGISTER, json=credentials(password="short"))

    assert response.status_code == 422
    assert rejected_fields(response) == {"password"}


async def test_register_rejects_an_overlong_password(
    api_client: AsyncClient,
) -> None:
    """bcrypt silently ignores everything past 72 bytes.

    Truncating would make two different long passwords hash identically, so
    we reject instead.
    """
    response = await api_client.post(REGISTER, json=credentials(password="a" * 80))

    assert response.status_code == 422
    assert rejected_fields(response) == {"password"}


async def test_register_rejects_a_malformed_email(api_client: AsyncClient) -> None:
    """The 422 must be about the EMAIL."""
    response = await api_client.post(REGISTER, json=credentials(email="not-email"))

    assert response.status_code == 422
    assert rejected_fields(response) == {"email"}


async def test_register_rejects_an_unknown_field(api_client: AsyncClient) -> None:
    """extra="forbid" on UserCreate.

    Silently ignoring an unknown field would let a client believe it had set
    something it had not — and on a user object, that could be `role`.
    """
    response = await api_client.post(
        REGISTER, json=credentials(is_admin=True)
    )

    assert response.status_code == 422
    assert "is_admin" in rejected_fields(response)


async def test_the_base_credentials_are_actually_valid(
    api_client: AsyncClient,
) -> None:
    """GUARD AGAINST THE WHOLE FILE SILENTLY TESTING NOTHING.

    Every test here builds on `credentials()`. If that base payload is
    invalid for any reason — a reserved email domain, a rule change, a typo —
    then the tests that expect success fail loudly, but the tests that expect
    REJECTION keep passing for entirely the wrong reason.

    This one assertion makes the base payload's validity an explicit,
    independently checked fact rather than an assumption.
    """
    response = await api_client.post(REGISTER, json=credentials())

    assert response.status_code == 201, (
        "The base credentials used by every test in this file are not "
        f"accepted by the API: {response.text}"
    )


# --- Login ------------------------------------------------------------------


async def test_login_returns_a_token_pair(api_client: AsyncClient) -> None:
    await api_client.post(REGISTER, json=credentials())

    response = await api_client.post(
        LOGIN, json={"email": EMAIL, "password": PASSWORD}
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "access_token",
        "refresh_token",
        "token_type",
        "expires_in",
    }
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 900          # 15 minutes, in SECONDS


async def test_login_is_case_insensitive_on_email(
    api_client: AsyncClient,
) -> None:
    """Normalisation must be applied on BOTH sides of the comparison.

    If registration lowercases and login does not, a user who signed up as
    'TECH@...' can never log in again.
    """
    await api_client.post(REGISTER, json=credentials())

    response = await api_client.post(
        LOGIN, json={"email": "TECH@Example.COM", "password": PASSWORD}
    )

    assert response.status_code == 200


async def test_login_with_a_wrong_password_returns_401(
    api_client: AsyncClient,
) -> None:
    await api_client.post(REGISTER, json=credentials())

    response = await api_client.post(
        LOGIN, json={"email": EMAIL, "password": "wrong-password-entirely"}
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"


async def test_login_error_is_identical_for_unknown_and_wrong_password(
    api_client: AsyncClient,
) -> None:
    """THE USER-ENUMERATION TEST.

    If "no such account" and "wrong password" produce different responses,
    the login endpoint becomes an oracle: an attacker submits addresses and
    learns which ones are registered. That is valuable on its own and makes
    credential stuffing far cheaper.

    Byte-identical bodies AND identical status codes are the requirement.
    """
    await api_client.post(REGISTER, json=credentials())

    wrong_password = await api_client.post(
        LOGIN, json={"email": EMAIL, "password": "wrong-password-entirely"}
    )
    unknown_user = await api_client.post(
        LOGIN, json={"email": "nobody@example.com", "password": PASSWORD}
    )

    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.json() == unknown_user.json()


async def test_401_includes_www_authenticate_header(
    api_client: AsyncClient,
) -> None:
    """Required by RFC 7235 for a 401. Almost everyone omits it."""
    response = await api_client.post(
        LOGIN, json={"email": EMAIL, "password": PASSWORD}
    )

    assert response.headers["www-authenticate"] == "Bearer"


# --- Protected routes -------------------------------------------------------


async def test_me_returns_the_current_user(api_client: AsyncClient) -> None:
    tokens = await register_and_login(api_client)

    response = await api_client.get(ME, headers=auth_header(tokens["access_token"]))

    assert response.status_code == 200
    assert response.json()["email"] == EMAIL


async def test_me_without_a_token_returns_401(api_client: AsyncClient) -> None:
    assert (await api_client.get(ME)).status_code == 401


async def test_me_with_a_garbage_token_returns_401(
    api_client: AsyncClient,
) -> None:
    response = await api_client.get(ME, headers=auth_header("not-a-jwt"))

    assert response.status_code == 401


async def test_me_with_a_forged_token_returns_401(
    api_client: AsyncClient,
) -> None:
    """A structurally perfect token signed with the wrong key.

    This is what the JWT secret actually defends against — and why leaking
    it is total authentication bypass.
    """
    forged = jwt.encode(
        {"sub": "1", "type": "access", "exp": 9999999999, "iat": 1000000000},
        "attacker-chosen-secret",
        algorithm="HS256",
    )

    response = await api_client.get(ME, headers=auth_header(forged))

    assert response.status_code == 401


async def test_refresh_token_is_rejected_on_a_protected_route(
    api_client: AsyncClient,
) -> None:
    """PRIVILEGE ESCALATION, blocked.

    Both tokens are validly signed by the same key, so only the `type` claim
    distinguishes them. Without that check a refresh token would work
    everywhere an access token does — turning a 15-minute exposure window
    into a seven-day one.
    """
    tokens = await register_and_login(api_client)

    response = await api_client.get(
        ME, headers=auth_header(tokens["refresh_token"])
    )

    assert response.status_code == 401


# --- Refresh ----------------------------------------------------------------


async def test_refresh_returns_a_new_working_pair(
    api_client: AsyncClient,
) -> None:
    tokens = await register_and_login(api_client)

    response = await api_client.post(
        REFRESH, json={"refresh_token": tokens["refresh_token"]}
    )

    assert response.status_code == 200
    new_tokens = response.json()

    # The new access token actually works.
    me = await api_client.get(ME, headers=auth_header(new_tokens["access_token"]))
    assert me.status_code == 200


async def test_refresh_rotates_the_refresh_token(
    api_client: AsyncClient,
) -> None:
    """You get a NEW refresh token, not the one you sent.

    Refresh token rotation: each is used once, which limits the damage from
    a stolen one and makes its reuse detectable in Phase 4B.
    """
    tokens = await register_and_login(api_client)

    response = await api_client.post(
        REFRESH, json={"refresh_token": tokens["refresh_token"]}
    )

    assert response.json()["refresh_token"] != tokens["refresh_token"]


async def test_access_token_is_rejected_by_refresh(
    api_client: AsyncClient,
) -> None:
    """The other direction, so the type check cannot be half-implemented."""
    tokens = await register_and_login(api_client)

    response = await api_client.post(
        REFRESH, json={"refresh_token": tokens["access_token"]}
    )

    assert response.status_code == 401


async def test_refresh_with_garbage_returns_401(api_client: AsyncClient) -> None:
    response = await api_client.post(REFRESH, json={"refresh_token": "nonsense"})

    assert response.status_code == 401


# --- Token contents ---------------------------------------------------------


async def test_token_payload_contains_no_secrets(
    api_client: AsyncClient,
) -> None:
    """A JWT IS SIGNED, NOT ENCRYPTED.

    Decoded here with NO key and NO verification, exactly as any holder of
    the token could. Nothing sensitive may be in there.
    """
    tokens = await register_and_login(api_client)

    payload = jwt.decode(
        tokens["access_token"], options={"verify_signature": False}
    )

    assert PASSWORD not in str(payload)
    assert "password" not in payload
    assert "password_hash" not in payload
    assert payload["type"] == "access"
    assert payload["role"] == "technician"


async def test_refresh_token_carries_no_role_claim(
    api_client: AsyncClient,
) -> None:
    """A long-lived, readable credential should carry the bare minimum.

    The refresh token exists only to prove identity long enough to mint a
    new access token. Every extra claim is data sitting in something valid
    for a week.
    """
    tokens = await register_and_login(api_client)

    payload = jwt.decode(
        tokens["refresh_token"], options={"verify_signature": False}
    )

    assert "role" not in payload
    assert "email" not in payload
