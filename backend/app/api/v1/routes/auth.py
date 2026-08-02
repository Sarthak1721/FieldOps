"""Authentication endpoints."""

from fastapi import APIRouter, status

from app.api.deps import AuthServiceDep, CurrentUser
from app.schemas.auth import LoginRequest, RefreshRequest, TokenPair
from app.schemas.user import UserCreate, UserRead

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create an account",
    responses={409: {"description": "That email is already registered."}},
)
async def register(payload: UserCreate, auth_service: AuthServiceDep) -> UserRead:
    """Create a user.

    OPEN FOR NOW, AND THAT IS A KNOWN GAP. Anyone can register, and worse,
    anyone can register with `role: "admin"` — because UserCreate accepts a
    role and nothing here checks who is asking.

    That is closed in Phase 4B, where this endpoint requires an admin and
    role assignment becomes a privileged operation. It is called out here
    rather than left to be discovered, because "self-service admin
    registration" is a genuine, shipped-to-production class of vulnerability.

    Note the response is UserRead, which has no password_hash field — so
    even though the service returns the full ORM object, FastAPI strips it.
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
    responses={401: {"description": "Invalid credentials."}},
)
async def login(payload: LoginRequest, auth_service: AuthServiceDep) -> TokenPair:
    """Authenticate and receive an access/refresh pair.

    A POST, even though it reads rather than writes, for two reasons: GET
    puts parameters in the URL, and URLs are logged by every proxy, browser
    and access log between here and the client. Passwords must never appear
    in a URL. GET responses are also cacheable, which is catastrophic for a
    response containing credentials.
    """
    user = await auth_service.authenticate(payload.email, payload.password)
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
