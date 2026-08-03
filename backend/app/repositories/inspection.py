"""Inspection data access — and the home of the N+1 lesson.

Every read method here decides EXPLICITLY what related data to load. That is
forced on us by `lazy="raise"` on the model, and it is the point: the loading
strategy is a query decision, made where the query is built, visible in code
review.
"""

from collections.abc import Sequence

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.inspection import Inspection, InspectionResult


class InspectionRepository:
    """Query and persist Inspection rows. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- Reads --------------------------------------------------------------

    async def get_by_id(self, inspection_id: int) -> Inspection | None:
        """Fetch one inspection WITH its inspector loaded.

        `selectinload(Inspection.inspector)` is not optional here — the
        response schema embeds the inspector, and with lazy="raise" touching
        an unloaded relationship raises instead of quietly querying.
        """
        result = await self._session.execute(
            select(Inspection)
            .where(Inspection.id == inspection_id)
            .options(selectinload(Inspection.inspector))
        )
        return result.scalar_one_or_none()

    async def list_for_asset(
        self,
        asset_id: int,
        *,
        limit: int,
        offset: int,
        result_filter: InspectionResult | None = None,
    ) -> Sequence[Inspection]:
        """One page of inspections for one asset, newest first.

        WHY selectinload AND NOT joinedload — the two eager-loading
        strategies, and the difference matters for pagination:

          joinedload   emits ONE query with a LEFT JOIN. Efficient for
                       many-to-one, but on a one-to-many it multiplies rows,
                       and LIMIT then applies to the JOINED row count rather
                       than to the parent — so "10 inspections" can silently
                       return 4. This is a genuinely common bug.

          selectinload emits TWO queries: the parents, then the children via
                       `WHERE inspector_id IN (...)`. LIMIT applies to the
                       parent query, so pagination is correct.

        Two queries beats one wrong answer. Here `inspector` is many-to-one
        so joinedload would be safe, but using selectinload uniformly means
        nobody has to re-derive that analysis per relationship.
        """
        stmt = (
            select(Inspection)
            .where(Inspection.asset_id == asset_id)
            .options(selectinload(Inspection.inspector))
            # Matches ix_inspections_asset_id_performed_at exactly, so
            # Postgres serves the filter and the sort from one index with no
            # separate sort step. `id` breaks ties: two inspections can share
            # a performed_at, and tied rows have no guaranteed order, which
            # would make pages overlap.
            .order_by(Inspection.performed_at.desc(), Inspection.id.desc())
            .limit(limit)
            .offset(offset)
        )
        if result_filter is not None:
            stmt = stmt.where(Inspection.result == result_filter)

        rows = await self._session.execute(stmt)
        return rows.scalars().all()

    async def count_for_asset(
        self, asset_id: int, *, result_filter: InspectionResult | None = None
    ) -> int:
        stmt = (
            select(func.count())
            .select_from(Inspection)
            .where(Inspection.asset_id == asset_id)
        )
        if result_filter is not None:
            stmt = stmt.where(Inspection.result == result_filter)
        rows = await self._session.execute(stmt)
        return rows.scalar_one()

    async def summaries_for_assets(
        self, asset_ids: Sequence[int]
    ) -> dict[int, tuple[int, object, object]]:
        """Aggregate inspection state for MANY assets in ONE query.

        THE N+1 FIX, and the reason this method exists at all.

        The naive way to render a list of 50 assets showing "last inspected"
        is to loop and ask per asset:

            for asset in assets:                    # 1 query for the assets
                latest = await repo.latest(asset.id)   # + 1 query EACH
                                                       # = 51 queries

        That is the N+1 problem. It is invisible in development with three
        rows and lethal in production with fifty — every query is a network
        round trip, so 51 sequential round trips at 2ms each is over 100ms
        of pure waiting.

        This does it in ONE grouped query regardless of how many assets you
        pass. DISTINCT ON is Postgres-specific and exactly right here: it
        returns the first row of each group under the given ORDER BY, which
        is "the latest inspection per asset" without a window function or a
        correlated subquery.

        Returns a dict keyed by asset_id so the caller can look up in O(1)
        rather than searching a list per asset — an N+1 in memory instead of
        in SQL is still an N+1.
        """
        if not asset_ids:
            return {}

        # Latest inspection per asset.
        latest = (
            select(
                Inspection.asset_id,
                Inspection.performed_at,
                Inspection.result,
            )
            .where(Inspection.asset_id.in_(asset_ids))
            .distinct(Inspection.asset_id)
            .order_by(Inspection.asset_id, Inspection.performed_at.desc())
        )

        # Totals per asset.
        totals = (
            select(Inspection.asset_id, func.count().label("total"))
            .where(Inspection.asset_id.in_(asset_ids))
            .group_by(Inspection.asset_id)
        )

        latest_rows = (await self._session.execute(latest)).all()
        total_rows = (await self._session.execute(totals)).all()

        counts = {row.asset_id: row.total for row in total_rows}
        summaries: dict[int, tuple[int, object, object]] = {}
        for row in latest_rows:
            summaries[row.asset_id] = (
                counts.get(row.asset_id, 0),
                row.performed_at,
                row.result,
            )
        # Assets with no inspections at all still need an entry, or the
        # caller has to handle two shapes of missing.
        for asset_id in asset_ids:
            summaries.setdefault(asset_id, (0, None, None))

        return summaries

    # --- Writes -------------------------------------------------------------

    def add(self, inspection: Inspection) -> Inspection:
        self._session.add(inspection)
        return inspection

    @staticmethod
    def _with_inspector(stmt: Select) -> Select:
        """Shared eager-load, so no read path forgets it."""
        return stmt.options(selectinload(Inspection.inspector))
