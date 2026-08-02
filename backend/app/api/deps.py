"""Shared FastAPI dependencies — the wiring between layers.

Routers do not construct services. Services do not construct repositories.
Each declares what it needs and FastAPI assembles the chain per request:

    get_db  ->  get_asset_repository  ->  get_asset_service  ->  route

That indirection is what makes every layer independently replaceable in a
test. It is also the "D" in SOLID made concrete: high-level code depends on
an abstraction (a Depends marker), not on a constructor call.
"""

from typing import Annotated

from fastapi import Depends, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import AuthenticationError
from app.db.session import get_db
from app.models.user import User
from app.repositories.asset import AssetRepository
from app.repositories.user import UserRepository
from app.schemas.sorting import AssetSortField, SortOrder
from app.services.asset import AssetService
from app.services.auth import AuthService

# Named alias so routes read `db: DbSession` instead of repeating the full
# Annotated[...] every time. Purely for readability; identical behaviour.
DbSession = Annotated[AsyncSession, Depends(get_db)]


def get_asset_repository(session: DbSession) -> AssetRepository:
    """Build a repository bound to this request's session."""
    return AssetRepository(session)


def get_asset_service(
    repository: Annotated[AssetRepository, Depends(get_asset_repository)],
    session: DbSession,
) -> AssetService:
    """Build a service bound to this request's repository and session.

    Both parameters resolve to the SAME session object, because FastAPI
    caches each dependency per request by default. That matters enormously:
    if the repository and the service held different sessions, the service
    would commit a transaction that did not contain the repository's writes.
    """
    return AssetService(repository, session)


AssetServiceDep = Annotated[AssetService, Depends(get_asset_service)]


class PaginationParams:
    """Validated `limit` and `offset` query parameters.

    A class used as a dependency: FastAPI inspects __init__ and turns its
    parameters into query parameters, with validation attached.

    WHY THE HARD CEILING ON limit: without `le=100`, a client can send
    ?limit=10000000 and ask your database to materialise the entire table
    into memory. That is a denial-of-service vector that costs one line to
    close. EVERY paginated endpoint needs a maximum page size.
    """

    def __init__(
        self,
        limit: Annotated[
            int,
            Query(ge=1, le=100, description="Rows per page (max 100)."),
        ] = 20,
        offset: Annotated[
            int,
            Query(ge=0, description="Rows to skip."),
        ] = 0,
    ) -> None:
        self.limit = limit
        self.offset = offset


PaginationDep = Annotated[PaginationParams, Depends()]


class SortParams:
    """Validated `sort_by` and `sort_order` query parameters.

    Both are Enums, so FastAPI rejects anything outside the allowlist with a
    422 before our code runs. That is what makes ORDER BY injection
    unexpressible — see app/schemas/sorting.py for why an allowlist is the
    only defence available in an ORDER BY position.
    """

    def __init__(
        self,
        sort_by: Annotated[
            AssetSortField, Query(description="Column to sort by.")
        ] = AssetSortField.CREATED_AT,
        sort_order: Annotated[
            SortOrder, Query(description="Sort direction.")
        ] = SortOrder.DESC,
    ) -> None:
        self.sort_by = sort_by
        self.sort_order = sort_order


SortDep = Annotated[SortParams, Depends()]


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

def get_user_repository(session: DbSession) -> UserRepository:
    return UserRepository(session)


def get_auth_service(
    repository: Annotated[UserRepository, Depends(get_user_repository)],
    session: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthService:
    return AuthService(repository, session, settings)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]

# HTTPBearer parses `Authorization: Bearer <token>` and nothing else.
#
# auto_error=False so a MISSING header reaches our code as None instead of
# HTTPBearer raising its own 403 with its own body shape. We want every auth
# failure to produce the same 401 envelope as every other error in this API —
# and 403 would be the wrong code anyway, since a missing token means
# unauthenticated, not forbidden.
_bearer_scheme = HTTPBearer(auto_error=False, description="Access token.")


async def get_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)
    ],
    auth_service: AuthServiceDep,
) -> User:
    """Resolve the caller from their bearer token, or raise 401.

    THE DEPENDENCY EVERYTHING ELSE COMPOSES WITH.

    A route that declares `user: CurrentUser` is guaranteed an
    authenticated, ACTIVE user — or it never runs. There is no `if user is
    None` to forget, because the alternative to having a user is the handler
    not executing at all. That is the difference between a check and a
    guarantee.

    This is also the concrete answer to "why does FastAPI cache dependencies
    per request?". This function performs a database read. Three separate
    dependencies asking for the current user in one request would otherwise
    be three round trips; caching makes it one.
    """
    if credentials is None:
        raise AuthenticationError("Not authenticated.")

    return await auth_service.resolve_access_token(credentials.credentials)


#: Use this in route signatures: `user: CurrentUser`.
CurrentUser = Annotated[User, Depends(get_current_user)]
