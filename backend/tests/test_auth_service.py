"""Unit tests for AuthService — no database, no HTTP, no bcrypt cost.

Fakes for the repositories and the session, so the SECURITY RULES can be
tested in microseconds rather than through a full stack.
"""

import pytest

from app.core.config import Settings
from app.core.exceptions import AuthenticationError
from app.core.security import hash_password
from app.models.user import User, UserRole
from app.services.auth import AuthService

PASSWORD = "correct-horse-battery"
ROUNDS = 4


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None, JWT_SECRET_KEY="unit-test-secret", BCRYPT_ROUNDS=ROUNDS
    )


def make_user(
    user_id: int = 1,
    email: str = "tech@example.com",
    *,
    is_active: bool = True,
    role: UserRole = UserRole.TECHNICIAN,
) -> User:
    return User(
        id=user_id,
        email=email,
        full_name="Test User",
        role=role,
        is_active=is_active,
        token_version=1,
        password_hash=hash_password(PASSWORD, rounds=ROUNDS),
    )


class FakeUserRepository:
    def __init__(self, users: list[User] | None = None) -> None:
        self.users = users or []

    async def get_by_id(self, user_id: int) -> User | None:
        return next((u for u in self.users if u.id == user_id), None)

    async def get_by_email(self, email: str) -> User | None:
        return next((u for u in self.users if u.email == email), None)

    def add(self, user: User) -> User:
        self.users.append(user)
        return user


class FakeRevokedTokenRepository:
    def __init__(self) -> None:
        self.revoked: set[str] = set()

    async def is_revoked(self, jti: str) -> bool:
        return jti in self.revoked

    def revoke(self, *, jti: str, expires_at: object) -> None:
        self.revoked.add(jti)


class FakeSession:
    def __init__(self) -> None:
        self.commits = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        pass

    async def refresh(self, obj: object) -> None:
        pass


def build_service(
    users: list[User] | None = None, settings: Settings | None = None
) -> tuple[AuthService, FakeUserRepository, FakeRevokedTokenRepository, FakeSession]:
    user_repo = FakeUserRepository(users)
    token_repo = FakeRevokedTokenRepository()
    session = FakeSession()
    service = AuthService(
        user_repo,
        token_repo,
        session,
        settings
        or Settings(
            _env_file=None, JWT_SECRET_KEY="unit-test-secret", BCRYPT_ROUNDS=ROUNDS
        ),
    )
    return service, user_repo, token_repo, session


# --- The timing defence -----------------------------------------------------


async def test_authenticate_hashes_even_when_no_user_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE TIMING-ATTACK DEFENCE, tested deterministically.

    Verifying a password takes ~250ms at production cost; returning early
    takes ~5ms. That gap is measurable over the network, so "no such user"
    becomes identifiable by TIMING even when the response body is identical —
    and the whole user-enumeration defence collapses.

    The fix is to hash a dummy value anyway. Asserting that with a stopwatch
    would be flaky, so we assert the MECHANISM instead: verify_password was
    called. Delete that line from the service and this test fails, with no
    timing measurement involved.

    General technique: when the property you care about is hard to observe
    directly, test the mechanism that produces it.
    """
    calls: list[tuple[str, str]] = []

    def spy(password: str, password_hash: str) -> bool:
        calls.append((password, password_hash))
        return False

    monkeypatch.setattr("app.services.auth.verify_password", spy)
    service, *_ = build_service(users=[])

    with pytest.raises(AuthenticationError):
        await service.authenticate("nobody@example.com", PASSWORD)

    assert len(calls) == 1, (
        "authenticate() returned early for an unknown user. That makes the "
        "no-such-user path measurably faster and defeats the identical-"
        "response defence."
    )


async def test_authenticate_uses_a_real_hash_for_the_dummy_comparison() -> None:
    """The dummy must be a genuine bcrypt hash, or the timing does not match.

    Comparing against a malformed string returns immediately, which would
    reintroduce exactly the gap the dummy exists to close.
    """
    from app.core.security import verify_password
    from app.services.auth import _DUMMY_HASH

    assert _DUMMY_HASH.startswith("$2b$")
    assert verify_password("anything at all", _DUMMY_HASH) is False


# --- Identical failures -----------------------------------------------------


async def test_all_three_failure_modes_raise_the_same_error() -> None:
    """Unknown email, wrong password and deactivated account must be
    indistinguishable to the caller. Only the LOGS may differ."""
    active = make_user(1, "active@example.com")
    inactive = make_user(2, "inactive@example.com", is_active=False)
    service, *_ = build_service([active, inactive])

    errors = []
    for email, password in [
        ("nobody@example.com", PASSWORD),
        ("active@example.com", "wrong-password"),
        ("inactive@example.com", PASSWORD),
    ]:
        with pytest.raises(AuthenticationError) as exc_info:
            await service.authenticate(email, password)
        errors.append(exc_info.value.message)

    assert len(set(errors)) == 1, f"Failure messages differ: {errors}"


async def test_authenticate_succeeds_for_valid_credentials() -> None:
    """The rule must not be over-broad — correct credentials still work."""
    user = make_user()
    service, *_ = build_service([user])

    assert await service.authenticate(user.email, PASSWORD) is user


# --- Token versioning -------------------------------------------------------


async def test_tokens_embed_the_current_token_version() -> None:
    import jwt

    user = make_user()
    service, *_ = build_service([user])

    access, refresh, _ = service.issue_tokens(user)

    for token in (access, refresh):
        payload = jwt.decode(token, options={"verify_signature": False})
        assert payload["ver"] == 1


async def test_logout_everywhere_bumps_the_version_and_commits() -> None:
    user = make_user()
    service, _users, _tokens, session = build_service([user])

    await service.logout_everywhere(user)

    assert user.token_version == 2
    assert session.commits == 1


async def test_a_stale_token_version_is_rejected() -> None:
    """Tokens minted before the bump stop validating, immediately."""
    user = make_user()
    service, *_ = build_service([user])
    access, _refresh, _ = service.issue_tokens(user)

    await service.logout_everywhere(user)

    with pytest.raises(AuthenticationError):
        await service.resolve_access_token(access)


async def test_a_current_token_version_is_accepted() -> None:
    """The check must not reject everything."""
    user = make_user()
    service, *_ = build_service([user])
    access, _refresh, _ = service.issue_tokens(user)

    assert await service.resolve_access_token(access) is user


# --- Revocation -------------------------------------------------------------


async def test_logout_denylists_the_refresh_token() -> None:
    user = make_user()
    service, _users, tokens, _session = build_service([user])
    _access, refresh, _ = service.issue_tokens(user)

    await service.logout(refresh)

    assert len(tokens.revoked) == 1


async def test_a_revoked_refresh_token_cannot_be_used() -> None:
    user = make_user()
    service, *_ = build_service([user])
    _access, refresh, _ = service.issue_tokens(user)
    await service.logout(refresh)

    with pytest.raises(AuthenticationError):
        await service.refresh(refresh)


async def test_logout_with_an_invalid_token_does_not_raise() -> None:
    """Logout must be idempotent and must never fail."""
    service, _users, tokens, _session = build_service([])

    await service.logout("not-a-token")

    assert tokens.revoked == set()


# --- Deactivation -----------------------------------------------------------


async def test_a_deactivated_user_cannot_use_an_existing_token() -> None:
    """The reason get_current_user re-reads the user instead of trusting
    the token's claims."""
    user = make_user()
    service, *_ = build_service([user])
    access, _refresh, _ = service.issue_tokens(user)

    # Control: it works before deactivation, so the failure below is
    # attributable to that change and nothing else.
    assert await service.resolve_access_token(access) is user

    user.is_active = False

    with pytest.raises(AuthenticationError):
        await service.resolve_access_token(access)


async def test_a_deactivated_user_cannot_refresh() -> None:
    user = make_user()
    service, *_ = build_service([user])
    _access, refresh, _ = service.issue_tokens(user)

    user.is_active = False

    with pytest.raises(AuthenticationError):
        await service.refresh(refresh)
