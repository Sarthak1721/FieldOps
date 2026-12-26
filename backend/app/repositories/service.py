"""Service data access. The ONLY place service SQL is allowed to live.

Rules for this layer:
  * it knows about SQLAlchemy and nothing about HTTP,
  * it never raises domain exceptions (returning None is data access saying
    "no row"; deciding that is a 404 is a BUSINESS decision, made above),
  * it never commits. Transaction boundaries belong to the service, because
    only the service knows when a business operation is complete.

It is also the only place that knows soft-deleted rows exist. Every read
excludes them by default; a caller has to ask explicitly to see them. Put
that filter anywhere else and one forgotten WHERE clause resurrects deleted
data in a report.
"""

from collections.abc import Sequence

from sqlalchemy import Select, asc, case, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.service import (
    Service,
    ServiceCriticality,
    ServiceStatus,
    ServiceType,
)
from app.schemas.sorting import ServiceSortField, SortOrder

#: low, medium, high, critical, in the order the enum declares them.
#:
#: The column is TEXT, so sorting by it directly is alphabetical: critical,
#: high, low, medium. That looks sorted at a glance, which is what makes it a
#: nasty one.
_BY_IMPORTANCE = case(
    *(
        (Service.criticality == level, rank)
        for rank, level in enumerate(ServiceCriticality)
    )
)


class ServiceRepository:
    """Query and persist Service rows.

    A class rather than loose functions so the session is supplied once, at
    construction, instead of threaded through every call. That also makes it
    trivial to substitute a fake in service unit tests.
    """

    # Maps a validated enum member to a real column object.
    #
    # This is the ONLY bridge between client input and a SQL identifier, and
    # it is a plain dict lookup — no string ever reaches the query builder.
    # Even if someone bypassed the enum, a missing key raises KeyError rather
    # than producing SQL.
    _SORT_COLUMNS = {
        ServiceSortField.SLUG: Service.slug,
        ServiceSortField.NAME: Service.name,
        ServiceSortField.STATUS: Service.status,
        ServiceSortField.CRITICALITY: _BY_IMPORTANCE,
        ServiceSortField.TEAM: Service.team,
        ServiceSortField.CREATED_AT: Service.created_at,
        ServiceSortField.UPDATED_AT: Service.updated_at,
    }

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- Reads --------------------------------------------------------------

    async def get_by_id(
        self, service_id: int, *, include_deleted: bool = False
    ) -> Service | None:
        """Fetch one service by primary key, or None.

        A select() rather than session.get(), because get() cannot express the
        deleted_at filter — it looks up by primary key alone. We lose the
        identity-map shortcut and gain correctness, which is the right trade.
        """
        stmt = select(Service).where(Service.id == service_id)
        if not include_deleted:
            stmt = stmt.where(Service.deleted_at.is_(None))
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_for_update(self, service_id: int) -> Service | None:
        """Fetch one service and LOCK its row until the transaction ends.

        For decisions that depend on more than this row: "may it be retired?"
        and "is it healthy again?" both need its incidents too. Whoever holds
        the lock can read those and act on them, knowing that nobody else is
        halfway through the same decision. Everyone else waits here.

        `populate_existing` is what makes the wait worth it. The service may
        already be in this session, loaded before the lock was granted. Without
        this SQLAlchemy would hand back that old copy, and the decision would
        be made on exactly the stale value the lock was meant to rule out.
        """
        result = await self._session.execute(
            select(Service)
            .where(Service.id == service_id, Service.deleted_at.is_(None))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def get_by_slug(
        self, slug: str, *, include_deleted: bool = False
    ) -> Service | None:
        """Fetch one service by its short name, or None.

        Excluding deleted rows by default is what makes slug REUSE work: after
        soft-deleting checkout-api, the uniqueness pre-check must not find it,
        or creating a replacement would 409 against an invisible row.
        """
        stmt = select(Service).where(Service.slug == slug)
        if not include_deleted:
            stmt = stmt.where(Service.deleted_at.is_(None))
        result = await self._session.execute(stmt)
        # scalar_one_or_none() raises if MORE than one row comes back. That is
        # what we want: the partial unique index guarantees at most one LIVE
        # row per slug, so two would mean the index is gone.
        return result.scalar_one_or_none()

    async def list(
        self,
        *,
        limit: int,
        offset: int,
        status: ServiceStatus | None = None,
        service_type: ServiceType | None = None,
        search: str | None = None,
        sort_by: ServiceSortField = ServiceSortField.CREATED_AT,
        sort_order: SortOrder = SortOrder.DESC,
        include_deleted: bool = False,
    ) -> Sequence[Service]:
        """Return one page of services."""
        stmt = self._apply_filters(
            select(Service),
            status=status,
            service_type=service_type,
            search=search,
            include_deleted=include_deleted,
        )
        stmt = self._apply_sort(stmt, sort_by, sort_order)

        result = await self._session.execute(stmt.limit(limit).offset(offset))
        return result.scalars().all()

    async def count(
        self,
        *,
        status: ServiceStatus | None = None,
        service_type: ServiceType | None = None,
        search: str | None = None,
        include_deleted: bool = False,
    ) -> int:
        """Count rows matching the same filters, ignoring paging."""
        stmt = self._apply_filters(
            select(func.count()).select_from(Service),
            status=status,
            service_type=service_type,
            search=search,
            include_deleted=include_deleted,
        )
        result = await self._session.execute(stmt)
        return result.scalar_one()

    # --- Query construction -------------------------------------------------

    @staticmethod
    def _apply_filters(
        stmt: Select,
        *,
        status: ServiceStatus | None,
        service_type: ServiceType | None,
        search: str | None,
        include_deleted: bool,
    ) -> Select:
        """Shared WHERE clauses, so list() and count() cannot drift apart.

        If these were duplicated, someone would add a filter to one and not
        the other, and pagination would report a total that does not match the
        rows returned.
        """
        if not include_deleted:
            # The one clause that must never be forgotten. Living here means
            # it cannot be.
            stmt = stmt.where(Service.deleted_at.is_(None))
        if status is not None:
            stmt = stmt.where(Service.status == status)
        if service_type is not None:
            stmt = stmt.where(Service.service_type == service_type)
        if search:
            # ilike = case-insensitive LIKE. The pattern is a BOUND PARAMETER,
            # so the user cannot inject SQL — contrast with ORDER BY, where
            # binding is impossible and an allowlist is the only defence.
            #
            # Note the leading wildcard prevents a btree index from being
            # used. Fine at this scale; Phase 6 replaces it with real
            # full-text search.
            pattern = f"%{search}%"
            stmt = stmt.where(Service.name.ilike(pattern) | Service.slug.ilike(pattern))
        return stmt

    @classmethod
    def _apply_sort(
        cls, stmt: Select, sort_by: ServiceSortField, sort_order: SortOrder
    ) -> Select:
        """Apply ORDER BY from an allowlisted column, plus a tiebreaker.

        THE TIEBREAKER IS NOT OPTIONAL.

        Sorting by `status` alone leaves thousands of rows tied. SQL does not
        promise any particular order among tied rows, and Postgres genuinely
        returns them differently between calls — so page 2 can repeat or skip
        rows from page 1, and the user sees duplicates.

        Appending a UNIQUE column (id) guarantees a TOTAL order: no ties, and
        therefore a stable, reproducible pagination sequence.
        """
        column = cls._SORT_COLUMNS[sort_by]
        direction = asc if sort_order is SortOrder.ASC else desc

        return stmt.order_by(direction(column), Service.id.desc())

    # --- Writes -------------------------------------------------------------

    def add(self, service: Service) -> Service:
        """Stage a new service for insertion.

        Deliberately NOT async and deliberately NOT committing. session.add()
        only records intent in memory — no SQL runs until flush or commit.
        Naming it `add` rather than `create` keeps that honest.
        """
        self._session.add(service)
        return service

    async def flush(self) -> None:
        """Send pending changes to the database WITHOUT committing.

        Needed when you want a server-generated id before the transaction
        ends — for example to write an audit row referencing the new service.
        """
        await self._session.flush()

    async def hard_delete(self, service: Service) -> None:
        """Physically remove the row. Still no commit.

        Named `hard_delete` rather than `delete` on purpose: the default for
        this application is a SOFT delete, and a method called `delete` that
        destroys data would be a loaded gun. Make the destructive option say
        so at the call site.
        """
        await self._session.delete(service)
