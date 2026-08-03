"""End-to-end tests for the authentication endpoints.

Real Postgres, real hashing, real tokens. Marked `integration`.

Note that creating a user now requires an admin, so most tests here use
`admin_client`. The admin itself is created directly in the database by the
fixture — see conftest.create_user_directly for why that is necessary rather
than a shortcut.
"""

import jwt
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import UserRole
from tests.conftest import (
    DEFAULT_PASSWORD,
    auth_header,
    create_user_directly,
    login,
)

pytestmark = pytest.mark.integration

CREATE_USER = "/api/v1/auth/users"
LOGIN = "/api/v1/auth/login"
REFRESH = "/api/v1/auth/refresh"
LOGOUT = "/api/v1/auth/logout"
LOGOUT_ALL = "/api/v1/auth/logout-all"
ME = "/api/v1/auth/me"

EMAIL = "newuser@example.com"


def credentials(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "email": EMAIL,
        "password": DEFAULT_PASSWORD,
        "full_name": "New User",
    }
    body.update(overrides)
    return body


def rejected_fields(response: object) -> set[str]:
    """Which fields a 422 actually complained about.

    A test that asserts a status code alone cannot tell you WHY that status
    came back. Two tests here once got their 422 from a reserved email TLD
    rather than from the rule each one names, and would have passed with that
    rule deleted. When several rules produce the same code, assert on the
    detail that distinguishes them.
    """
    return {detail["field"] for detail in response.json()["error"]["details"]}


# --- Creating users (admin only) --------------------------------------------


async def test_create_user_returns_201_without_the_password(
    admin_client: AsyncClient,
) -> None:
    """Neither the password nor its hash may appear in a response.

    UserRead declares no password_hash field, so FastAPI strips it even
    though the service returns the full ORM object — the safety does not
    depend on the handler being careful.
    """
    response = await admin_client.post(CREATE_USER, json=credentials())

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == EMAIL
    assert "password" not in body
    assert "password_hash" not in body
    assert DEFAULT_PASSWORD not in response.text


async def test_create_user_requires_authentication(
    api_client: AsyncClient,
) -> None:
    """THE PHASE 4A HOLE, CLOSED.

    This endpoint was previously open and accepted a `role`, so anyone could
    self-register as an admin.
    """
    response = await api_client.post(CREATE_USER, json=credentials())

    assert response.status_code == 401


async def test_technician_cannot_create_users(
    technician_client: AsyncClient,
) -> None:
    """403, not 401. We know exactly who they are; they may not do this.

    Retrying with the same credentials fixes a 401 after logging in. It will
    never fix a 403.
    """
    response = await technician_client.post(CREATE_USER, json=credentials())

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "permission_denied"


async def test_supervisor_cannot_create_users(
    supervisor_client: AsyncClient,
) -> None:
    """Roles are listed explicitly, never compared by ordering.

    A supervisor outranks a technician for assets and still may not manage
    users. `if role >= SUPERVISOR` would have granted this by accident.
    """
    response = await supervisor_client.post(CREATE_USER, json=credentials())

    assert response.status_code == 403


async def test_created_user_defaults_to_the_least_privileged_role(
    admin_client: AsyncClient,
) -> None:
    """Security defaults must fail CLOSED."""
    response = await admin_client.post(CREATE_USER, json=credentials())

    assert response.json()["role"] == "technician"


async def test_create_user_normalises_email_case(
    admin_client: AsyncClient,
) -> None:
    response = await admin_client.post(
        CREATE_USER, json=credentials(email="  NEWUSER@Example.COM  ")
    )

    assert response.json()["email"] == EMAIL


async def test_create_user_rejects_a_duplicate_email_with_409(
    admin_client: AsyncClient,
) -> None:
    await admin_client.post(CREATE_USER, json=credentials())

    response = await admin_client.post(CREATE_USER, json=credentials())

    assert response.status_code == 409
    assert response.json()["error"]["details"]["field"] == "email"


async def test_create_user_rejects_a_short_password(
    admin_client: AsyncClient,
) -> None:
    response = await admin_client.post(
        CREATE_USER, json=credentials(password="short")
    )

    assert response.status_code == 422
    assert rejected_fields(response) == {"password"}


async def test_create_user_rejects_an_overlong_password(
    admin_client: AsyncClient,
) -> None:
    """bcrypt silently ignores everything past 72 bytes, so we reject."""
    response = await admin_client.post(
        CREATE_USER, json=credentials(password="a" * 80)
    )

    assert response.status_code == 422
    assert rejected_fields(response) == {"password"}


async def test_create_user_rejects_a_malformed_email(
    admin_client: AsyncClient,
) -> None:
    response = await admin_client.post(
        CREATE_USER, json=credentials(email="not-email")
    )

    assert response.status_code == 422
    assert rejected_fields(response) == {"email"}


async def test_create_user_rejects_an_unknown_field(
    admin_client: AsyncClient,
) -> None:
    """extra="forbid" on UserCreate. On a user object, a silently ignored
    unknown field could be `role`."""
    response = await admin_client.post(
        CREATE_USER, json=credentials(is_admin=True)
    )

    assert response.status_code == 422
    assert "is_admin" in rejected_fields(response)


async def test_the_base_credentials_are_actually_valid(
    admin_client: AsyncClient,
) -> None:
    """Guard against the whole file silently testing nothing.

    Tests expecting SUCCESS fail loudly when the base payload breaks, but
    tests expecting REJECTION keep passing for the wrong reason. This makes
    the payload's validity an independently checked fact.
    """
    response = await admin_client.post(CREATE_USER, json=credentials())

    assert response.status_code == 201, (
        "The base credentials used by every test in this file are not "
        f"accepted by the API: {response.text}"
    )


# --- Login ------------------------------------------------------------------


async def test_login_returns_a_token_pair(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )

    response = await api_client.post(
        LOGIN, json={"email": user.email, "password": DEFAULT_PASSWORD}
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
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    """Normalisation must be applied on BOTH sides of the comparison."""
    await create_user_directly(db_session, email=EMAIL, role=UserRole.TECHNICIAN)

    response = await api_client.post(
        LOGIN, json={"email": "NEWUSER@Example.COM", "password": DEFAULT_PASSWORD}
    )

    assert response.status_code == 200


async def test_login_with_a_wrong_password_returns_401(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    await create_user_directly(db_session, email=EMAIL, role=UserRole.TECHNICIAN)

    response = await api_client.post(
        LOGIN, json={"email": EMAIL, "password": "wrong-password-entirely"}
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"


async def test_login_error_is_identical_for_unknown_and_wrong_password(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    """THE USER-ENUMERATION TEST.

    If "no such account" and "wrong password" differ, login becomes an
    oracle: an attacker submits addresses and learns which are registered.
    """
    await create_user_directly(db_session, email=EMAIL, role=UserRole.TECHNICIAN)

    wrong_password = await api_client.post(
        LOGIN, json={"email": EMAIL, "password": "wrong-password-entirely"}
    )
    unknown_user = await api_client.post(
        LOGIN, json={"email": "nobody@example.com", "password": DEFAULT_PASSWORD}
    )

    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.content == unknown_user.content


async def test_401_includes_www_authenticate_header(
    api_client: AsyncClient,
) -> None:
    """Required by RFC 7235 for a 401. Almost everyone omits it."""
    response = await api_client.post(
        LOGIN, json={"email": EMAIL, "password": DEFAULT_PASSWORD}
    )

    assert response.headers["www-authenticate"] == "Bearer"


# --- Rate limiting ----------------------------------------------------------


async def test_login_is_rate_limited(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    """An identical-response login endpoint is still brute-forceable.

    Five attempts per minute is generous for a person fumbling a password and
    hopeless for an attacker. Note the limiter runs as a DEPENDENCY, before
    the handler — so a throttled request never reaches bcrypt, and the
    limiter cannot itself become the denial of service.
    """
    await create_user_directly(db_session, email=EMAIL, role=UserRole.TECHNICIAN)
    body = {"email": EMAIL, "password": "wrong-password-entirely"}

    codes = [
        (await api_client.post(LOGIN, json=body)).status_code for _ in range(7)
    ]

    assert codes[:5] == [401] * 5
    assert codes[5:] == [429] * 2


async def test_a_successful_login_clears_the_throttle(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    """REGRESSION TEST for a real bug.

    The limiter's own docstring promised reset-on-success, and nothing ever
    called it. The counter therefore included SUCCESSFUL logins — so someone
    who mistyped twice, got it right, then signed in on a second device was
    four attempts into a five-attempt budget, and a shared office address
    exhausted it in seconds.

    The defect's shape was worse than its effect: the documentation WAS the
    specification and it was lying. Nobody writes a test for behaviour the
    comments say is already handled.

    The limit exists to slow down GUESSING, not to ration correct logins.
    """
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    wrong = {"email": EMAIL, "password": "wrong-password-entirely"}

    # Burn four of the five attempts.
    for _ in range(4):
        assert (await api_client.post(LOGIN, json=wrong)).status_code == 401

    # A correct login must succeed AND clear the counter.
    await login(api_client, user.email)

    # Four more failures must still be 401s, not 429s. Without the reset the
    # very first of these would be rejected.
    for attempt in range(4):
        response = await api_client.post(LOGIN, json=wrong)
        assert response.status_code == 401, (
            f"Attempt {attempt + 1} after a successful login returned "
            f"{response.status_code}; the throttle was not cleared."
        )


async def test_rate_limit_response_includes_retry_after(
    api_client: AsyncClient,
) -> None:
    """RFC 6585. Without it, well-behaved clients retry in a tight loop and
    cause the overload the limit exists to prevent."""
    body = {"email": EMAIL, "password": "nope"}
    for _ in range(6):
        response = await api_client.post(LOGIN, json=body)

    assert response.status_code == 429
    assert response.headers["retry-after"] == "60"
    assert response.json()["error"]["code"] == "rate_limited"


# --- Protected routes -------------------------------------------------------


async def test_me_returns_the_current_user(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    tokens = await login(api_client, user.email)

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

    This is what the JWT secret actually defends against — and why leaking it
    is total authentication bypass.
    """
    forged = jwt.encode(
        {"sub": "1", "type": "access", "exp": 9999999999, "iat": 1000000000},
        "attacker-chosen-secret",
        algorithm="HS256",
    )

    response = await api_client.get(ME, headers=auth_header(forged))

    assert response.status_code == 401


async def test_refresh_token_is_rejected_on_a_protected_route(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    """PRIVILEGE ESCALATION, blocked.

    Both tokens are signed by the same key, so only the `type` claim
    distinguishes them. Without that check a refresh token would work
    everywhere an access token does — turning a 15-minute exposure window
    into seven days.
    """
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    tokens = await login(api_client, user.email)

    response = await api_client.get(
        ME, headers=auth_header(tokens["refresh_token"])
    )

    assert response.status_code == 401


# --- Refresh ----------------------------------------------------------------


async def test_refresh_returns_a_new_working_pair(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    tokens = await login(api_client, user.email)

    response = await api_client.post(
        REFRESH, json={"refresh_token": tokens["refresh_token"]}
    )

    assert response.status_code == 200
    new_tokens = response.json()
    me = await api_client.get(ME, headers=auth_header(new_tokens["access_token"]))
    assert me.status_code == 200


async def test_refresh_rotates_the_refresh_token(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    """Each refresh token is used once, limiting the damage from a stolen one."""
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    tokens = await login(api_client, user.email)

    response = await api_client.post(
        REFRESH, json={"refresh_token": tokens["refresh_token"]}
    )

    assert response.json()["refresh_token"] != tokens["refresh_token"]


async def test_access_token_is_rejected_by_refresh(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    tokens = await login(api_client, user.email)

    response = await api_client.post(
        REFRESH, json={"refresh_token": tokens["access_token"]}
    )

    assert response.status_code == 401


# --- Logout -----------------------------------------------------------------


async def test_logout_revokes_the_refresh_token(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    """The denylist doing its job.

    After logout the refresh token is dead, so the session cannot renew
    itself and dies for good once the access token expires.
    """
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    tokens = await login(api_client, user.email)

    logout = await api_client.post(
        LOGOUT, json={"refresh_token": tokens["refresh_token"]}
    )
    assert logout.status_code == 204

    response = await api_client.post(
        REFRESH, json={"refresh_token": tokens["refresh_token"]}
    )
    assert response.status_code == 401


async def test_logout_leaves_the_access_token_working(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    """THE HONEST LIMITATION, asserted rather than hidden.

    Plain logout revokes the REFRESH token only. The access token keeps
    working until it expires — up to 15 minutes — because killing it would
    mean a denylist lookup on every request across the entire API.

    This test documents that trade-off in executable form. If someone later
    decides 15 minutes is unacceptable, this test tells them exactly what
    behaviour they are changing.
    """
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    tokens = await login(api_client, user.email)
    await api_client.post(LOGOUT, json={"refresh_token": tokens["refresh_token"]})

    response = await api_client.get(ME, headers=auth_header(tokens["access_token"]))

    assert response.status_code == 200


async def test_logout_is_idempotent(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    """Logging out twice must succeed twice."""
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    tokens = await login(api_client, user.email)
    body = {"refresh_token": tokens["refresh_token"]}

    assert (await api_client.post(LOGOUT, json=body)).status_code == 204
    assert (await api_client.post(LOGOUT, json=body)).status_code == 204


async def test_logout_with_garbage_still_returns_204(
    api_client: AsyncClient,
) -> None:
    """Logout must never fail. An error would leave a client stuck
    'logged in' in its UI with no way out."""
    response = await api_client.post(LOGOUT, json={"refresh_token": "nonsense"})

    assert response.status_code == 204


async def test_logout_all_kills_the_access_token_immediately(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    """THE 'MY LAPTOP WAS STOLEN' BUTTON.

    One integer increment on users.token_version invalidates every token
    that user holds — on every device, including unexpired access tokens.

    It is free because get_current_user already loads the user row to check
    is_active. A decision made in Phase 4A for an unrelated reason is what
    makes immediate global revocation cost nothing.
    """
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    tokens = await login(api_client, user.email)
    headers = auth_header(tokens["access_token"])

    # Control: the token works right now. Without this the 401 below could be
    # caused by expiry or a stale token rather than by the revocation.
    assert (await api_client.get(ME, headers=headers)).status_code == 200

    assert (await api_client.post(LOGOUT_ALL, headers=headers)).status_code == 204

    assert (await api_client.get(ME, headers=headers)).status_code == 401


async def test_logout_all_kills_the_refresh_token_too(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    tokens = await login(api_client, user.email)
    await api_client.post(
        LOGOUT_ALL, headers=auth_header(tokens["access_token"])
    )

    response = await api_client.post(
        REFRESH, json={"refresh_token": tokens["refresh_token"]}
    )

    assert response.status_code == 401


async def test_logout_all_requires_authentication(
    api_client: AsyncClient,
) -> None:
    assert (await api_client.post(LOGOUT_ALL)).status_code == 401


async def test_a_fresh_login_works_after_logout_all(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    """Revocation must not lock the user out permanently.

    The new token carries the bumped version, so it validates.
    """
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    old = await login(api_client, user.email)
    await api_client.post(LOGOUT_ALL, headers=auth_header(old["access_token"]))

    new = await login(api_client, user.email)

    response = await api_client.get(ME, headers=auth_header(new["access_token"]))
    assert response.status_code == 200


# --- Token contents ---------------------------------------------------------


async def test_token_payload_contains_no_secrets(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    """A JWT IS SIGNED, NOT ENCRYPTED.

    Decoded here with NO key and NO verification, exactly as any holder of
    the token could.
    """
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    tokens = await login(api_client, user.email)

    payload = jwt.decode(
        tokens["access_token"], options={"verify_signature": False}
    )

    assert DEFAULT_PASSWORD not in str(payload)
    assert "password" not in payload
    assert "password_hash" not in payload
    assert payload["type"] == "access"
    assert payload["role"] == "technician"
    assert payload["ver"] == 1


async def test_refresh_token_carries_no_role_claim(
    api_client: AsyncClient, db_session: AsyncSession
) -> None:
    """A long-lived, readable credential should carry the bare minimum."""
    user = await create_user_directly(
        db_session, email=EMAIL, role=UserRole.TECHNICIAN
    )
    tokens = await login(api_client, user.email)

    payload = jwt.decode(
        tokens["refresh_token"], options={"verify_signature": False}
    )

    assert "role" not in payload
    assert "email" not in payload
    assert payload["ver"] == 1
