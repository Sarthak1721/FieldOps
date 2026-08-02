"""Asset data access. The ONLY place asset SQL is allowed to live.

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

from sqlalchemy import Select, asc, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset, AssetStatus, AssetType
from app.schemas.sorting import AssetSortField, SortOrder


class AssetRepository:
    """Query and persist Asset rows.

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
        AssetSortField.TAG: Asset.tag,
        AssetSortField.NAME: Asset.name,
        AssetSortField.STATUS: Asset.status,
        AssetSortField.CRITICALITY: Asset.criticality,
        AssetSortField.INSTALLED_ON: Asset.installed_on,
        AssetSortField.CREATED_AT: Asset.created_at,
        AssetSortField.UPDATED_AT: Asset.updated_at,
    }

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- Reads --------------------------------------------------------------

    async def get_by_id(
        self, asset_id: int, *, include_deleted: bool = False
    ) -> Asset | None:
        """Fetch one asset by primary key, or None.

        A select() rather than session.get(), because get() cannot express the
        deleted_at filter — it looks up by primary key alone. We lose the
        identity-map shortcut and gain correctness, which is the right trade.
        """
        stmt = select(Asset).where(Asset.id == asset_id)
        if not include_deleted:
            stmt = stmt.where(Asset.deleted_at.is_(None))
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_tag(
        self, tag: str, *, include_deleted: bool = False
    ) -> Asset | None:
        """Fetch one asset by its physical tag, or None.

        Excluding deleted rows by default is what makes tag REUSE work: after
        soft-deleting PUMP-014, the uniqueness pre-check must not find it, or
        creating a replacement would 409 against an invisible row.
        """
        stmt = select(Asset).where(Asset.tag == tag)
        if not include_deleted:
            stmt = stmt.where(Asset.deleted_at.is_(None))
        result = await self._session.execute(stmt)
        # scalar_one_or_none() raises if MORE than one row comes back. That is
        # what we want: the partial unique index guarantees at most one LIVE
        # row per tag, so two would mean the index is gone.
        return result.scalar_one_or_none()

    async def list(
        self,
        *,
        limit: int,
        offset: int,
        status: AssetStatus | None = None,
        asset_type: AssetType | None = None,
        search: str | None = None,
        sort_by: AssetSortField = AssetSortField.CREATED_AT,
        sort_order: SortOrder = SortOrder.DESC,
        include_deleted: bool = False,
    ) -> Sequence[Asset]:
        """Return one page of assets."""
        stmt = self._apply_filters(
            select(Asset),
            status=status,
            asset_type=asset_type,
            search=search,
            include_deleted=include_deleted,
        )
        stmt = self._apply_sort(stmt, sort_by, sort_order)

        result = await self._session.execute(stmt.limit(limit).offset(offset))
        return result.scalars().all()

    async def count(
        self,
        *,
        status: AssetStatus | None = None,
        asset_type: AssetType | None = None,
        search: str | None = None,
        include_deleted: bool = False,
    ) -> int:
        """Count rows matching the same filters, ignoring paging."""
        stmt = self._apply_filters(
            select(func.count()).select_from(Asset),
            status=status,
            asset_type=asset_type,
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
        status: AssetStatus | None,
        asset_type: AssetType | None,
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
            stmt = stmt.where(Asset.deleted_at.is_(None))
        if status is not None:
            stmt = stmt.where(Asset.status == status)
        if asset_type is not None:
            stmt = stmt.where(Asset.asset_type == asset_type)
        if search:
            # ilike = case-insensitive LIKE. The pattern is a BOUND PARAMETER,
            # so the user cannot inject SQL — contrast with ORDER BY, where
            # binding is impossible and an allowlist is the only defence.
            #
            # Note the leading wildcard prevents a btree index from being
            # used. Fine at this scale; Phase 6 replaces it with real
            # full-text search.
            pattern = f"%{search}%"
            stmt = stmt.where(Asset.name.ilike(pattern) | Asset.tag.ilike(pattern))
        return stmt

    @classmethod
    def _apply_sort(
        cls, stmt: Select, sort_by: AssetSortField, sort_order: SortOrder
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

        return stmt.order_by(direction(column), Asset.id.desc())

    # --- Writes -------------------------------------------------------------

    def add(self, asset: Asset) -> Asset:
        """Stage a new asset for insertion.

        Deliberately NOT async and deliberately NOT committing. session.add()
        only records intent in memory — no SQL runs until flush or commit.
        Naming it `add` rather than `create` keeps that honest.
        """
        self._session.add(asset)
        return asset

    async def flush(self) -> None:
        """Send pending changes to the database WITHOUT committing.

        Needed when you want a server-generated id before the transaction
        ends — for example to write an audit row referencing the new asset.
        """
        await self._session.flush()

    async def hard_delete(self, asset: Asset) -> None:
        """Physically remove the row. Still no commit.

        Named `hard_delete` rather than `delete` on purpose: the default for
        this application is a SOFT delete, and a method called `delete` that
        destroys data would be a loaded gun. Make the destructive option say
        so at the call site.
        """
        await self._session.delete(asset)
