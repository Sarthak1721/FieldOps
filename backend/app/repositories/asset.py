"""Asset data access. The ONLY place asset SQL is allowed to live.

Rules for this layer:
  * it knows about SQLAlchemy and nothing about HTTP,
  * it never raises domain exceptions (returning None is data access saying
    "no row"; deciding that is a 404 is a BUSINESS decision, made above),
  * it never commits. Transaction boundaries belong to the service, because
    only the service knows when a business operation is complete.

That last rule is what lets a service create an asset and write an audit log
entry in ONE transaction. If the repository committed, they would be two.
"""

from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset, AssetStatus, AssetType


class AssetRepository:
    """Query and persist Asset rows.

    A class rather than loose functions so the session is supplied once, at
    construction, instead of threaded through every call. That also makes it
    trivial to substitute a fake in service unit tests.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- Reads --------------------------------------------------------------

    async def get_by_id(self, asset_id: int) -> Asset | None:
        """Fetch one asset by primary key, or None.

        session.get() is not the same as a select(). It checks the session's
        IDENTITY MAP first and returns the already-loaded object without
        touching the database if it is there. For repeated lookups inside one
        request that is a free performance win.
        """
        return await self._session.get(Asset, asset_id)

    async def get_by_tag(self, tag: str) -> Asset | None:
        """Fetch one asset by its physical tag, or None."""
        result = await self._session.execute(
            select(Asset).where(Asset.tag == tag)
        )
        # scalar_one_or_none() raises if MORE than one row comes back. That is
        # what we want: `tag` is UNIQUE, so two rows means the constraint is
        # gone and we should fail loudly rather than silently pick one.
        return result.scalar_one_or_none()

    async def list(
        self,
        *,
        limit: int,
        offset: int,
        status: AssetStatus | None = None,
        asset_type: AssetType | None = None,
        search: str | None = None,
    ) -> Sequence[Asset]:
        """Return one page of assets, newest first.

        Filters are applied only when supplied, so one method serves every
        combination instead of a combinatorial explosion of methods.
        """
        stmt = select(Asset)
        stmt = self._apply_filters(
            stmt, status=status, asset_type=asset_type, search=search
        )

        # ORDER BY is not optional when paginating. Without it Postgres may
        # return rows in ANY order, and that order can differ between calls —
        # so page 2 can repeat or skip rows from page 1. Ordering by a UNIQUE
        # column (id) also guarantees a total order with no ties.
        stmt = stmt.order_by(Asset.id.desc()).limit(limit).offset(offset)

        result = await self._session.execute(stmt)
        return result.scalars().all()

    async def count(
        self,
        *,
        status: AssetStatus | None = None,
        asset_type: AssetType | None = None,
        search: str | None = None,
    ) -> int:
        """Count rows matching the same filters, ignoring paging.

        A separate query on purpose. Window-function tricks that return rows
        and the total together look clever and stop being usable the moment
        you need a cursor instead of an offset.
        """
        stmt = select(func.count()).select_from(Asset)
        stmt = self._apply_filters(
            stmt, status=status, asset_type=asset_type, search=search
        )
        result = await self._session.execute(stmt)
        return result.scalar_one()

    @staticmethod
    def _apply_filters(
        stmt,
        *,
        status: AssetStatus | None,
        asset_type: AssetType | None,
        search: str | None,
    ):
        """Shared WHERE clauses, so list() and count() cannot drift apart.

        If these were duplicated, someone would add a filter to one and not
        the other, and your pagination would report a total that does not
        match the rows you returned.
        """
        if status is not None:
            stmt = stmt.where(Asset.status == status)
        if asset_type is not None:
            stmt = stmt.where(Asset.asset_type == asset_type)
        if search:
            # ilike = case-insensitive LIKE. The bound parameter is escaped by
            # the driver, so the user cannot inject SQL — but note this cannot
            # use a plain btree index because of the leading wildcard. Fine at
            # this scale; Phase 6 replaces it with real full-text search.
            pattern = f"%{search}%"
            stmt = stmt.where(Asset.name.ilike(pattern) | Asset.tag.ilike(pattern))
        return stmt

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
        The transaction is still open and still rollback-able.
        """
        await self._session.flush()

    async def delete(self, asset: Asset) -> None:
        """Stage a deletion. Still no commit."""
        await self._session.delete(asset)
