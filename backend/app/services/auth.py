"""Authentication business logic.

No FastAPI import in this file. Everything here would work unchanged from a
CLI that creates the first admin, or from a background job that validates a
token on a websocket connection.
"""

import logging

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AuthenticationError, ConflictError
from app.core.security import (
    TokenError,
    create_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models.user import User
from app.repositories.user import UserRepository
from app.schemas.user import UserCreate

logger = logging.getLogger(__name__)

#: A real bcrypt hash of a random string, used to burn time when no user
#: exists. See authenticate() for why this matters.
_DUMMY_HASH = (
    "$2b$12$C6UzMDM.H6dfI/f/IKcEe.9NfL1sYCSMc8qNXwPMBWlnMSNsPJRWO"
)


class AuthService:
    """Credential verification and token issuance."""

    def __init__(
        self,
        repository: UserRepository,
        session: AsyncSession,
        settings: Settings,
    ) -> None:
        self._repository = repository
        self._session = session
        self._settings = settings

    # --- Registration -------------------------------------------------------

    async def register(self, payload: UserCreate) -> User:
        """Create a user, hashing the password before it is ever stored.

        The plaintext exists only as a local variable and is never logged,
        never written, and never returned. That is the entire discipline.
        """
        existing = await self._repository.get_by_email(payload.email)
        if existing is not None:
            raise ConflictError(
                f"An account with email '{payload.email}' already exists.",
                field="email",
            )

        user = User(
            email=payload.email,
            full_name=payload.full_name,
            role=payload.role,
            password_hash=hash_password(
                payload.password, rounds=self._settings.BCRYPT_ROUNDS
            ),
        )
        self._repository.add(user)

        try:
            await self._session.commit()
        except IntegrityError as exc:
            # Same TOCTOU race as asset tags: another request can insert
            # between our SELECT and our INSERT. The partial unique index is
            # the real guarantee; the pre-check only buys a nicer message.
            await self._session.rollback()
            raise ConflictError(
                f"An account with email '{payload.email}' already exists.",
                field="email",
            ) from exc

        await self._session.refresh(user)
        logger.info("Registered user id=%s role=%s", user.id, user.role.value)
        return user

    # --- Login --------------------------------------------------------------

    async def authenticate(self, email: str, password: str) -> User:
        """Verify credentials, or raise AuthenticationError.

        THREE DEFENCES, all deliberate:

        1. ONE error for every failure. No account, wrong password and
           deactivated account are indistinguishable to the caller.
           Otherwise login becomes a user-enumeration oracle — an attacker
           submits addresses and learns which ones exist.

        2. WE HASH EVEN WHEN THE USER DOES NOT EXIST. Verifying a password
           takes ~250ms; returning early takes ~5ms. That difference is
           measurable over the network, so a "user not found" response is
           identifiable by TIMING alone and defence 1 is worthless. Burning
           the same time on a dummy hash closes that channel.

        3. is_active is checked HERE, not only in the token. A deactivated
           user must not be able to log in at all.
        """
        user = await self._repository.get_by_email(email)

        if user is None:
            # Deliberate waste of CPU. See defence 2.
            verify_password(password, _DUMMY_HASH)
            logger.info("Login failed: no account for %s", email)
            raise AuthenticationError()

        if not verify_password(password, user.password_hash):
            logger.info("Login failed: bad password for user id=%s", user.id)
            raise AuthenticationError()

        if not user.is_active:
            logger.warning("Login blocked: user id=%s is deactivated", user.id)
            raise AuthenticationError()

        logger.info("Login succeeded for user id=%s", user.id)
        return user

    # --- Tokens -------------------------------------------------------------

    def issue_tokens(self, user: User) -> tuple[str, str, int]:
        """Mint an access/refresh pair. Returns (access, refresh, expires_in).

        WHY TWO TOKENS — the reason is narrower than people assume.

        A JWT is stateless: the server does not store it, so it cannot
        un-issue it. Whatever lifetime you choose IS your exposure window
        after a token is stolen. Fifteen minutes is a tolerable window;
        seven days is not.

        But asking a user to log in every fifteen minutes is unusable. So:
        a SHORT access token sent on every request, plus a LONG refresh
        token used only against /auth/refresh. The refresh token travels
        rarely, so it is exposed to fewer logs, proxies and browser
        extensions — and in Phase 4B it is the one we can revoke, because
        it is checked at a single endpoint rather than on every request.

        The ROLE is embedded in the access token. That is what makes
        authorization checks free — no database read per request. The cost
        is staleness: promote a user and their existing access token still
        carries the old role for up to fifteen minutes. That trade is the
        whole reason the access lifetime is short.
        """
        access = create_token(
            subject=str(user.id),
            token_type="access",
            settings=self._settings,
            # Claims a route may need without a database round trip.
            extra_claims={"role": user.role.value, "email": user.email},
        )
        refresh = create_token(
            subject=str(user.id),
            token_type="refresh",
            settings=self._settings,
            # NOTHING extra. A refresh token exists to prove identity long
            # enough to mint a new access token; every additional claim is
            # data sitting in a long-lived, readable credential.
        )
        expires_in = self._settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
        return access, refresh, expires_in

    async def refresh(self, refresh_token: str) -> tuple[User, str, str, int]:
        """Exchange a valid refresh token for a fresh pair.

        `expected_type="refresh"` is load-bearing: without it an ACCESS
        token would work here too. That sounds harmless until you realise
        the reverse also holds — a refresh token would work on every
        protected route, turning a 15-minute exposure window into a week.

        THE USER IS RE-READ FROM THE DATABASE, deliberately. This is the
        moment a deactivated account stops working, and where a role change
        takes effect. Skipping it — trusting the claims in the token — is
        what lets a fired employee keep working for a week.

        We also issue a NEW refresh token rather than reusing the old one.
        That is "refresh token rotation": each refresh token is used once,
        which limits the damage from a stolen one and makes theft
        detectable in Phase 4B.
        """
        try:
            payload = decode_token(
                refresh_token, expected_type="refresh", settings=self._settings
            )
        except TokenError as exc:
            raise AuthenticationError() from exc

        try:
            user_id = int(payload["sub"])
        except (KeyError, ValueError) as exc:
            logger.warning("Refresh token had a non-integer subject")
            raise AuthenticationError() from exc

        user = await self._repository.get_by_id(user_id)
        if user is None or not user.is_active:
            logger.warning("Refresh rejected for user id=%s", user_id)
            raise AuthenticationError()

        access, new_refresh, expires_in = self.issue_tokens(user)
        logger.info("Refreshed tokens for user id=%s", user.id)
        return user, access, new_refresh, expires_in

    async def resolve_access_token(self, token: str) -> User:
        """Turn an access token into a User, or raise.

        Called on every authenticated request, so it is deliberately cheap —
        one indexed primary-key lookup.

        WHY LOOK THE USER UP AT ALL, when the token already carries id,
        role and email? Because a token is a snapshot. Deactivate an account
        and the token keeps asserting the account is fine until it expires.
        One primary-key read per request is a small price for being able to
        revoke access immediately, and the identity map means repeated
        lookups within a request are free.
        """
        try:
            payload = decode_token(
                token, expected_type="access", settings=self._settings
            )
        except TokenError as exc:
            raise AuthenticationError() from exc

        try:
            user_id = int(payload["sub"])
        except (KeyError, ValueError) as exc:
            raise AuthenticationError() from exc

        user = await self._repository.get_by_id(user_id)
        if user is None:
            # Token is validly signed but the account is gone. Treat as
            # unauthenticated, not as a 404 — never confirm to an
            # unauthenticated caller that an id does or does not exist.
            raise AuthenticationError()

        if not user.is_active:
            logger.info("Rejected token for deactivated user id=%s", user.id)
            raise AuthenticationError()

        return user
