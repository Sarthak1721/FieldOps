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
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.repositories.asset import AssetRepository
from app.schemas.sorting import AssetSortField, SortOrder
from app.services.asset import AssetService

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
