"""Password hashing and JWT handling — the cryptographic primitives.

Everything here is pure: it takes values and returns values, touches no
database and knows nothing about HTTP. That makes it exhaustively unit
testable, which matters more here than anywhere else in the codebase — this
is the file where a subtle mistake becomes a breach rather than a bug.

RULE ZERO: never invent your own cryptography. Every function below is a thin
wrapper around a vetted library. The value we add is using it correctly.
"""

import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import bcrypt
import jwt

from app.core.config import Settings

logger = logging.getLogger(__name__)

#: bcrypt hashes at most 72 BYTES of input and silently ignores the rest.
#: That is not a bug, it is the algorithm — but it means "correct horse
#: battery staple plus 200 more characters" and "correct horse battery staple
#: plus 200 DIFFERENT characters" can hash identically. We reject over-long
#: passwords at the schema boundary rather than truncating silently.
BCRYPT_MAX_PASSWORD_BYTES = 72

TokenType = Literal["access", "refresh"]


# ---------------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------------


def hash_password(password: str, *, rounds: int) -> str:
    """Hash a password for storage.

    WHY bcrypt AND NOT sha256:
    SHA-256 is designed to be FAST — billions of hashes per second on a GPU.
    That is exactly wrong for passwords, where the attacker's job is to try
    every candidate. bcrypt is deliberately SLOW and the slowness is tunable
    via `rounds`, so you can keep pace with hardware for decades.

    SALTING is automatic. bcrypt.gensalt() generates 16 random bytes and
    embeds them in the output, so two users with the same password get
    different hashes. Without a salt, one precomputed rainbow table cracks
    every account at once, and identical hashes reveal identical passwords.

    The returned string contains the algorithm, the cost, the salt and the
    digest:

        $2b$12$LQv3c1yqBWVHxkd0LHAkCO....
         │   │  └─ salt + digest
         │   └──── cost factor (12)
         └──────── algorithm (bcrypt 2b)

    Storing all of that together is what lets you raise the cost factor later
    and still verify old hashes — each hash records how it was made.
    """
    if len(password.encode("utf-8")) > BCRYPT_MAX_PASSWORD_BYTES:
        # Defensive: the schema should have rejected this already. Failing
        # loudly beats silently hashing a truncated password.
        raise ValueError(
            f"Password exceeds bcrypt's {BCRYPT_MAX_PASSWORD_BYTES}-byte limit."
        )

    salt = bcrypt.gensalt(rounds=rounds)
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """Check a password against a stored hash.

    bcrypt.checkpw does a CONSTANT-TIME comparison — it takes the same
    amount of time whether the first byte differs or only the last one does.

    Why that matters: a naive `==` returns as soon as it finds a mismatch, so
    a nearly-correct guess takes measurably longer than a wrong one. An
    attacker who can time thousands of requests can recover a secret byte by
    byte. That is a TIMING ATTACK, and it is the reason you never compare
    secrets with `==`.

    Returns False rather than raising on a malformed hash. A corrupt row must
    not become a 500 that tells an attacker something interesting about the
    account.
    """
    try:
        return bcrypt.checkpw(
            password.encode("utf-8"), password_hash.encode("utf-8")
        )
    except ValueError:
        logger.warning("Malformed password hash encountered during verification")
        return False


# ---------------------------------------------------------------------------
# Keys for programs
# ---------------------------------------------------------------------------


def hash_key(key: str) -> str:
    """Hash a key that this application made up, to store it and to find it.

    SHA-256 HERE, ALTHOUGH IT IS WRONG FOR PASSWORDS. bcrypt is slow because
    passwords can be guessed: whoever has the hash tries the ones that people
    actually pick. Nobody picked this one. It is 256 random bits, and trying
    them all takes far longer than the universe is old, however fast each try.

    NO SALT EITHER, so the same key always has the same hash. That is what
    makes it possible to look it up in an index. With bcrypt every message
    would have to be compared with every key there is, a quarter of a second
    each.
    """
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# JWTs
# ---------------------------------------------------------------------------


def create_token(
    *,
    subject: str,
    token_type: TokenType,
    settings: Settings,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    """Mint a signed JWT.

    A JWT IS SIGNED, NOT ENCRYPTED. The payload is base64 — anyone holding
    the token can read every claim in it. Paste one into jwt.io and see for
    yourself. The signature proves nobody MODIFIED it; it does not hide
    anything.

    Consequence: never put a password, a card number or anything you would
    not print on a postcard into a token.

    Claims used here, and why each exists:
      sub  SUBJECT — who the token is about. Standard, and a string by spec.
      exp  EXPIRY — validated automatically by the library. Non-negotiable:
           a token without one is valid forever.
      iat  ISSUED AT — supports "invalidate everything issued before X".
      jti  JWT ID — a unique id per token. We do not use it yet; it is what
           a revocation list keys on in Phase 4B, and it cannot be added
           retroactively to tokens already in the wild.
      type ACCESS or REFRESH. Ours, not standard, and load-bearing —
           see decode_token.
    """
    now = datetime.now(timezone.utc)

    if token_type == "access":
        expires = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    else:
        expires = now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)

    payload: dict[str, Any] = {
        "sub": str(subject),
        "type": token_type,
        "iat": now,
        "exp": expires,
        "jti": str(uuid.uuid4()),
    }
    if extra_claims:
        payload.update(extra_claims)

    return jwt.encode(
        payload,
        settings.JWT_SECRET_KEY.get_secret_value(),
        algorithm=settings.JWT_ALGORITHM,
    )


class TokenError(Exception):
    """A token was absent, malformed, expired, or of the wrong type."""


def decode_token(
    token: str, *, expected_type: TokenType, settings: Settings
) -> dict[str, Any]:
    """Verify a token's signature and claims, or raise TokenError.

    TWO THINGS MAKE THIS SAFE, AND BOTH ARE EASY TO GET WRONG.

    1. `algorithms=[settings.JWT_ALGORITHM]` — an ALLOWLIST we control.
       The token carries its own `alg` header, and a library that trusts it
       can be attacked: the attacker sets alg="none", deletes the signature,
       and the token verifies. (Or, with an RS256 setup, sets alg="HS256" and
       signs with the PUBLIC key, which the server then uses as an HMAC
       secret.) Passing our own list means the header is never consulted.

    2. The `type` check below. An access token and a refresh token are both
       validly signed by the same key — so without this, a refresh token
       works anywhere an access token does. Since refresh tokens live for
       DAYS rather than minutes, that quietly converts your 15-minute
       exposure window into a week-long one. Token type is not metadata; it
       is an authorization boundary.

    Every failure raises the SAME exception with a vague message. Telling a
    caller whether a token was expired, forged or the wrong type is free
    reconnaissance; the detail goes to the logs.
    """
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY.get_secret_value(),
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        logger.info("Rejected expired token")
        raise TokenError("Token is not valid.") from exc
    except jwt.InvalidTokenError as exc:
        # Covers bad signature, malformed structure, missing required claims,
        # and alg mismatch. PyJWT raises subclasses of this for all of them.
        logger.warning("Rejected invalid token: %s", type(exc).__name__)
        raise TokenError("Token is not valid.") from exc

    if payload.get("type") != expected_type:
        logger.warning(
            "Rejected token of type %r where %r was required",
            payload.get("type"),
            expected_type,
        )
        raise TokenError("Token is not valid.")

    return payload
