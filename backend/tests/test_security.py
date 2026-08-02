"""Unit tests for the cryptographic primitives.

No database, no HTTP, no app. Pure functions in, pure assertions out — which
is exactly what you want for the file where a subtle mistake is a breach
rather than a bug.
"""

import time

import jwt
import pytest

from app.core.config import Settings
from app.core.security import (
    BCRYPT_MAX_PASSWORD_BYTES,
    TokenError,
    create_token,
    decode_token,
    hash_password,
    verify_password,
)

PASSWORD = "correct-horse-battery"
ROUNDS = 4  # test speed only; production rejects anything under 12


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        JWT_SECRET_KEY="test-secret-key",
        ACCESS_TOKEN_EXPIRE_MINUTES=15,
        REFRESH_TOKEN_EXPIRE_DAYS=7,
    )


# --- Password hashing -------------------------------------------------------


def test_hash_is_not_the_password() -> None:
    """The most basic property, and worth asserting explicitly."""
    assert hash_password(PASSWORD, rounds=ROUNDS) != PASSWORD


def test_correct_password_verifies() -> None:
    assert verify_password(PASSWORD, hash_password(PASSWORD, rounds=ROUNDS))


def test_wrong_password_does_not_verify() -> None:
    assert not verify_password("wrong", hash_password(PASSWORD, rounds=ROUNDS))


def test_the_same_password_hashes_differently_every_time() -> None:
    """SALTING, demonstrated.

    Two users with the same password must not share a hash. Without a salt,
    one precomputed rainbow table cracks every account at once, and identical
    hashes in a leaked database instantly reveal which users share a password.

    bcrypt.gensalt() supplies 16 random bytes per call, embedded in the
    output — which is why both hashes still verify.
    """
    first = hash_password(PASSWORD, rounds=ROUNDS)
    second = hash_password(PASSWORD, rounds=ROUNDS)

    assert first != second
    assert verify_password(PASSWORD, first)
    assert verify_password(PASSWORD, second)


def test_hash_records_its_own_cost_factor() -> None:
    """The cost is stored IN the hash, which is what makes upgrades possible.

    Raise BCRYPT_ROUNDS next year and old hashes still verify, because each
    one records how it was made. You can then re-hash on next login.
    """
    assert hash_password(PASSWORD, rounds=4).startswith("$2b$04$")
    assert hash_password(PASSWORD, rounds=5).startswith("$2b$05$")


def test_higher_cost_is_measurably_slower() -> None:
    """The security property IS the slowness. Assert it exists.

    Each +1 doubles the work, so 4 -> 8 is roughly 16x. A generous margin
    keeps this from flaking on a noisy machine while still failing if the
    cost factor were ever ignored.
    """
    start = time.perf_counter()
    hash_password(PASSWORD, rounds=4)
    fast = time.perf_counter() - start

    start = time.perf_counter()
    hash_password(PASSWORD, rounds=8)
    slow = time.perf_counter() - start

    assert slow > fast * 4


def test_malformed_hash_returns_false_instead_of_raising() -> None:
    """A corrupt row must not become a 500.

    A 500 on one account and a 401 on the others tells an attacker something
    interesting about that account.
    """
    assert verify_password(PASSWORD, "not-a-bcrypt-hash") is False


def test_overlong_password_is_rejected_not_truncated() -> None:
    """bcrypt ignores everything past 72 BYTES.

    Silently truncating means two different long passwords hash identically,
    so a user who thinks they have a 200-character passphrase actually has a
    72-byte one. We refuse rather than pretend.
    """
    with pytest.raises(ValueError, match="72"):
        hash_password("a" * (BCRYPT_MAX_PASSWORD_BYTES + 1), rounds=ROUNDS)


# --- JWT --------------------------------------------------------------------


def test_token_round_trips(settings: Settings) -> None:
    token = create_token(subject="42", token_type="access", settings=settings)

    payload = decode_token(token, expected_type="access", settings=settings)

    assert payload["sub"] == "42"
    assert payload["type"] == "access"


def test_payload_is_readable_without_the_secret(settings: Settings) -> None:
    """A JWT IS SIGNED, NOT ENCRYPTED — asserted, so nobody forgets.

    Anyone holding the token can read every claim. The signature proves the
    token was not MODIFIED; it hides nothing. This test exists to make that
    concrete for the next person who wonders whether they can put something
    sensitive in a claim. They cannot.
    """
    token = create_token(
        subject="42",
        token_type="access",
        settings=settings,
        extra_claims={"role": "admin"},
    )

    # No key. No verification. Full payload.
    visible = jwt.decode(token, options={"verify_signature": False})

    assert visible["role"] == "admin"
    assert visible["sub"] == "42"


def test_tampered_token_is_rejected(settings: Settings) -> None:
    """What the signature actually protects.

    Re-signing with a different key produces a structurally perfect token
    with a wrong signature. This is the attack the secret defends against —
    and why a leaked JWT_SECRET_KEY is total authentication bypass.
    """
    forged = jwt.encode(
        {"sub": "1", "type": "access", "role": "admin", "exp": 9999999999,
         "iat": 1000000000},
        "the-wrong-secret",
        algorithm="HS256",
    )

    with pytest.raises(TokenError):
        decode_token(forged, expected_type="access", settings=settings)


def test_alg_none_attack_is_rejected(settings: Settings) -> None:
    """THE CLASSIC JWT VULNERABILITY.

    An attacker takes a valid token, sets the header to alg="none", strips
    the signature, and sends it. A library that trusts the token's OWN `alg`
    header accepts it — total bypass, no secret required.

    We pass `algorithms=[settings.JWT_ALGORITHM]`, an allowlist WE control,
    so the header is never consulted.
    """
    unsigned = jwt.encode(
        {"sub": "1", "type": "access", "exp": 9999999999, "iat": 1000000000},
        key="",
        algorithm="none",
    )

    with pytest.raises(TokenError):
        decode_token(unsigned, expected_type="access", settings=settings)


def test_expired_token_is_rejected(settings: Settings) -> None:
    """Expiry is why a stolen access token stops working."""
    expired = Settings(
        _env_file=None,
        JWT_SECRET_KEY="test-secret-key",
        ACCESS_TOKEN_EXPIRE_MINUTES=-1,   # already in the past
    )
    token = create_token(subject="1", token_type="access", settings=expired)

    with pytest.raises(TokenError):
        decode_token(token, expected_type="access", settings=settings)


def test_refresh_token_cannot_be_used_as_an_access_token(
    settings: Settings,
) -> None:
    """THE PRIVILEGE-ESCALATION TEST.

    Both tokens are validly signed by the same key, so the signature check
    cannot tell them apart — only the `type` claim can.

    Without this check a refresh token works on every protected route. Since
    it lives for DAYS rather than minutes, that silently converts a
    15-minute exposure window into a week-long one. Token type is not
    metadata; it is an authorization boundary.
    """
    refresh = create_token(subject="1", token_type="refresh", settings=settings)

    with pytest.raises(TokenError):
        decode_token(refresh, expected_type="access", settings=settings)


def test_access_token_cannot_be_used_as_a_refresh_token(
    settings: Settings,
) -> None:
    """The other direction, so the check cannot be half-implemented."""
    access = create_token(subject="1", token_type="access", settings=settings)

    with pytest.raises(TokenError):
        decode_token(access, expected_type="refresh", settings=settings)


def test_every_token_has_a_unique_jti(settings: Settings) -> None:
    """jti is what a revocation list will key on in Phase 4B.

    It cannot be added retroactively to tokens already in the wild, which is
    why it is here before we need it.
    """
    first = decode_token(
        create_token(subject="1", token_type="access", settings=settings),
        expected_type="access",
        settings=settings,
    )
    second = decode_token(
        create_token(subject="1", token_type="access", settings=settings),
        expected_type="access",
        settings=settings,
    )

    assert first["jti"] != second["jti"]


def test_refresh_token_lives_longer_than_access_token(
    settings: Settings,
) -> None:
    """The whole reason two token types exist."""
    access = decode_token(
        create_token(subject="1", token_type="access", settings=settings),
        expected_type="access",
        settings=settings,
    )
    refresh = decode_token(
        create_token(subject="1", token_type="refresh", settings=settings),
        expected_type="refresh",
        settings=settings,
    )

    assert refresh["exp"] > access["exp"]
