"""Authentication endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import (
    AuthServiceDep,
    CurrentAdmin,
    CurrentUser,
    LoginRateLimitKey,
    get_login_limiter,
)
from app.core.rate_limit import SlidingWindowRateLimiter
from app.schemas.auth import LoginRequest, RefreshRequest, TokenPair
from app.schemas.user import UserCreate, UserRead

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/users",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create an account (admin only)",
    responses={
        401: {"description": "Not authenticated."},
        403: {"description": "Requires the admin role."},
        409: {"description": "That email is already registered."},
    },
)
async def create_user(
    payload: UserCreate,
    auth_service: AuthServiceDep,
    _admin: CurrentAdmin,
) -> UserRead:
    """Create a user. ADMIN ONLY.

    In Phase 4A this was an open `/auth/register` that accepted a `role` —
    so anyone could self-register as an admin. That is a real, shipped-to-
    production class of vulnerability, and closing it is the single most
    important change in Phase 4B.

    Two things fixed it:
      * `_admin: CurrentAdmin` — the requirement is in the SIGNATURE, so it
        appears in the OpenAPI schema and cannot be forgotten in a branch,
      * the path moved from `/auth/register` to `/auth/users`, because this
        is no longer self-service registration. It is an admin creating an
        account, and the URL should say so.

    The leading underscore on `_admin` signals the parameter exists for its
    side effect — the authorization check — rather than to be used in the
    body. Ruff would otherwise flag it as unused.

    THE BOOTSTRAP PROBLEM this creates: if only admins can create users, who
    creates the first admin? Answer: not an HTTP endpoint. A CLI command or
    a one-off migration, run by someone with server access. Any endpoint that
    "creates the first admin if none exists" is a backdoor waiting for a race
    condition.
    """
    user = await auth_service.register(payload)
    return UserRead.model_validate(user)


@router.post(
    "/login",
    response_model=TokenPair,
    # 200, not 201. Logging in does not CREATE a persistent resource — the
    # tokens are credentials, not something you can later GET by URL.
    status_code=status.HTTP_200_OK,
    summary="Exchange credentials for tokens",
    # The rate limiter is attached as a dependency rather than called inside
    # the handler, so it runs BEFORE any password hashing happens. A throttled
    # request should cost us nothing — otherwise the limiter itself becomes
    # the denial-of-service, burning 250ms of bcrypt per rejected attempt.
    responses={
        401: {"description": "Invalid credentials."},
        429: {"description": "Too many attempts."},
    },
)
async def login(
    payload: LoginRequest,
    auth_service: AuthServiceDep,
    limit_key: LoginRateLimitKey,
    limiter: Annotated[SlidingWindowRateLimiter, Depends(get_login_limiter)],
) -> TokenPair:
    """Authenticate and receive an access/refresh pair.

    A POST, even though it reads rather than writes, for two reasons: GET
    puts parameters in the URL, and URLs are logged by every proxy, browser
    and access log between here and the client. Passwords must never appear
    in a URL. GET responses are also cacheable, which is catastrophic for a
    response containing credentials.
    """
    user = await auth_service.authenticate(payload.email, payload.password)

    # Clear the throttle on SUCCESS. Without this the counter includes
    # successful logins, so someone who mistypes twice and then gets it right
    # is three attempts into a five-attempt budget — and a shared office
    # address exhausts it in seconds. The limit exists to slow down GUESSING,
    # not to ration correct logins.
    limiter.reset(limit_key)

    access, refresh, expires_in = auth_service.issue_tokens(user)
    return TokenPair(
        access_token=access, refresh_token=refresh, expires_in=expires_in
    )


@router.post(
    "/refresh",
    response_model=TokenPair,
    status_code=status.HTTP_200_OK,
    summary="Exchange a refresh token for a new pair",
    responses={401: {"description": "Refresh token is missing, invalid or expired."}},
)
async def refresh(
    payload: RefreshRequest, auth_service: AuthServiceDep
) -> TokenPair:
    """Rotate tokens.

    Note this route does NOT depend on get_current_user. The caller's access
    token has, by definition, expired — that is why they are here. The
    refresh token in the body is the credential being presented.

    A NEW refresh token comes back, not the one you sent. That is refresh
    token rotation: each is used once, so a stolen token has a short useful
    life and its reuse becomes detectable in Phase 4B.
    """
    _user, access, new_refresh, expires_in = await auth_service.refresh(
        payload.refresh_token
    )
    return TokenPair(
        access_token=access, refresh_token=new_refresh, expires_in=expires_in
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Log out of this session",
)
async def logout(
    payload: RefreshRequest, auth_service: AuthServiceDep
) -> Response:
    """Revoke this session's refresh token.

    ALWAYS 204, even for a token that is already expired, already revoked, or
    complete nonsense. Logout must be idempotent and must never fail —
    returning an error would leave a client stuck "logged in" in its UI with
    no way out.

    HONEST LIMITATION: the ACCESS token keeps working until it expires, up to
    15 minutes. Killing it immediately would mean a denylist lookup on every
    single request across the whole API — a permanent cost on every endpoint
    to shorten a fifteen-minute window on a rare action. Use /logout-all when
    that window actually matters.

    Requires no authentication: the refresh token in the body IS the
    credential. Demanding a valid access token as well would make logout
    impossible for exactly the users who most need it — the ones whose access
    token has expired.
    """
    await auth_service.logout(payload.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Log out of every session, immediately",
    responses={401: {"description": "Not authenticated."}},
)
async def logout_all(
    current_user: CurrentUser, auth_service: AuthServiceDep
) -> Response:
    """Invalidate every token this user holds, on every device, right now.

    Implemented as one integer increment on `users.token_version`. Every
    issued token carries the old value as a `ver` claim, and every
    authenticated request already compares it — so all of them, including
    unexpired access tokens, stop working on the next request.

    The check is FREE because get_current_user already loads the user row to
    honour `is_active`. A design decision made in Phase 4A for an unrelated
    reason is what makes immediate global revocation cost nothing.

    This is the "my laptop was stolen" button, and the one that should fire
    automatically whenever a password changes.
    """
    await auth_service.logout_everywhere(current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/me",
    response_model=UserRead,
    status_code=status.HTTP_200_OK,
    summary="Who am I?",
    responses={401: {"description": "Missing or invalid access token."}},
)
async def me(current_user: CurrentUser) -> UserRead:
    """Return the authenticated user.

    The entire body is one line, and that is the point. `current_user:
    CurrentUser` guarantees an authenticated, active user — there is no
    `if user is None` here because the handler cannot run without one.

    Clients use this after a page refresh to re-establish who they are
    without storing user details alongside the token.
    """
    return UserRead.model_validate(current_user)
