"""Manual and chunk data access — including the vector similarity search."""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.manual import Manual, ManualChunk, ManualStatus


@dataclass(frozen=True)
class SearchHit:
    """One retrieved chunk with its relevance score.

    A plain dataclass rather than an ORM object, because a similarity score
    is not a column — it is computed per query. Returning ORM instances would
    leave nowhere to put it, and bolting an attribute onto a mapped object at
    runtime is the kind of cleverness that breaks silently later.
    """

    chunk_id: int
    manual_id: int
    manual_title: str
    page_number: int | None
    content: str
    similarity: float


class ManualRepository:
    """Query and persist manuals and their chunks. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- Manuals ------------------------------------------------------------

    async def get_by_id(self, manual_id: int) -> Manual | None:
        return await self._session.get(Manual, manual_id)

    async def get_by_hash(self, asset_id: int, content_hash: str) -> Manual | None:
        """Deduplication lookup, before we spend anything on processing."""
        result = await self._session.execute(
            select(Manual).where(
                Manual.asset_id == asset_id, Manual.content_hash == content_hash
            )
        )
        return result.scalar_one_or_none()

    async def list_for_asset(self, asset_id: int) -> Sequence[Manual]:
        result = await self._session.execute(
            select(Manual)
            .where(Manual.asset_id == asset_id)
            .order_by(Manual.created_at.desc(), Manual.id.desc())
        )
        return result.scalars().all()

    def add(self, manual: Manual) -> Manual:
        self._session.add(manual)
        return manual

    # --- Chunks -------------------------------------------------------------

    def add_chunks(self, chunks: Sequence[ManualChunk]) -> None:
        """Stage many chunks at once.

        add_all rather than a loop of add(): it is one bulk operation for the
        unit of work instead of N, and SQLAlchemy can then batch the INSERTs.
        """
        self._session.add_all(chunks)

    async def count_chunks(self, manual_id: int) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(ManualChunk)
            .where(ManualChunk.manual_id == manual_id)
        )
        return result.scalar_one()

    # --- The queue ----------------------------------------------------------

    async def claim_next(self) -> int | None:
        """Move the oldest PENDING manual to PROCESSING. None if there is none.

        One UPDATE, so a manual is never picked without also being marked.

        Oldest by updated_at, not created_at. A manual that failed last week
        and was uploaded again just now joins the back of the queue instead of
        jumping ahead of everyone who was already waiting.
        """
        oldest = (
            select(Manual.id)
            .where(Manual.status == ManualStatus.PENDING)
            .order_by(Manual.updated_at, Manual.id)
            .limit(1)
            .scalar_subquery()
        )
        result = await self._session.execute(
            update(Manual)
            .where(Manual.id == oldest)
            .values(status=ManualStatus.PROCESSING)
            .returning(Manual.id)
        )
        return result.scalar_one_or_none()

    # --- Recovery -----------------------------------------------------------

    async def fail_interrupted(self, message: str) -> int:
        """Mark every manual stuck in PROCESSING as FAILED. Returns the count.

        A manual reaches PROCESSING and stays there if the worker dies halfway
        — a crash, a `docker compose down`, a power cut. Nothing else would
        ever move it on: it sits there forever, the uploader assumes it
        worked, and every question it should have answered comes back "not in
        the manuals" with no way to connect the two.

        A bulk UPDATE rather than fetch-then-loop. There is no per-row
        decision to make: the caller holds the worker lock, so nobody else is
        working and every PROCESSING row is abandoned by definition.

        PENDING rows are left alone. Nobody has started them, so nothing about
        them is in doubt and the worker simply gets to them next.

        FAILED rather than back to PENDING, deliberately. Re-queueing would
        retry work that may have died BECAUSE of the file — a malformed PDF
        that crashes the parser would then crash it on every boot, forever.
        Failing visibly puts a human in the loop, and re-uploading is one
        click — see claim_failed below, which is what makes that true.
        """
        result = await self._session.execute(
            update(Manual)
            .where(Manual.status == ManualStatus.PROCESSING)
            .values(status=ManualStatus.FAILED, error_message=message)
        )
        return result.rowcount or 0

    async def claim_failed(self, manual_id: int) -> bool:
        """Move one FAILED manual back to PENDING. False if it was not failed.

        ONE CONDITIONAL UPDATE, not a read followed by a write. Two people
        retrying the same file at once would both read "failed" and both queue
        it, and the manual would end up with every chunk stored twice. Here
        the database lets exactly one of them through.
        """
        result = await self._session.execute(
            update(Manual)
            .where(Manual.id == manual_id, Manual.status == ManualStatus.FAILED)
            .values(status=ManualStatus.PENDING, error_message=None)
        )
        return bool(result.rowcount)

    # --- The search ---------------------------------------------------------

    async def search(
        self,
        embedding: list[float],
        *,
        asset_id: int | None = None,
        limit: int = 5,
        min_similarity: float = 0.0,
    ) -> list[SearchHit]:
        """Nearest chunks to a query vector, most similar first.

        THE OPERATOR: `<=>` is pgvector's COSINE DISTANCE. It returns
        0 for identical direction and 2 for opposite, so smaller is better
        and ORDER BY sorts correctly with no tricks.

        We report SIMILARITY (1 - distance) rather than distance, because
        "0.87 similar" is intelligible to a human and "0.13 distant" is not.

        pgvector also offers `<->` (L2/Euclidean) and `<#>` (negative inner
        product). THEY ARE NOT INTERCHANGEABLE: the index was built with
        vector_cosine_ops, and querying with a different operator silently
        skips the index and falls back to a sequential scan. Fast in
        development with 50 rows; catastrophic in production. Index operator
        class and query operator must agree.

        The join to Manual is deliberate — the title is needed for a citation,
        and one join beats fetching titles per hit afterwards, which would be
        a small N+1.
        """
        distance = ManualChunk.embedding.cosine_distance(embedding)

        stmt = (
            select(
                ManualChunk.id,
                ManualChunk.manual_id,
                Manual.title,
                ManualChunk.page_number,
                ManualChunk.content,
                distance.label("distance"),
            )
            .join(Manual, Manual.id == ManualChunk.manual_id)
            # THE SECOND JOIN EXISTS BECAUSE OF A REAL BUG.
            #
            # Asset deletion is SOFT — the row survives with deleted_at set —
            # and the foreign key here is ondelete="RESTRICT", so nothing ever
            # removes a deleted asset's manuals. Without this predicate they
            # stayed indexed and searchable: /ask would ground an answer in
            # documentation for equipment removed from the register, and cite
            # a manual belonging to an asset the user can no longer open.
            #
            # It never showed up in use because reaching it needs two features
            # exercised together — delete an asset, THEN ask a question — and
            # nothing tested this query at all until now.
            .join(Asset, Asset.id == ManualChunk.asset_id)
            # Only search what finished processing. A manual mid-ingestion has
            # some chunks written and some not; including it would return
            # partial results that silently change between requests.
            .where(Manual.status == ManualStatus.READY)
            .where(Asset.deleted_at.is_(None))
        )

        if asset_id is not None:
            # Filters on the DENORMALISED column, so no extra join is needed
            # to narrow before the vector comparison.
            stmt = stmt.where(ManualChunk.asset_id == asset_id)

        # ORDER BY the distance expression, then LIMIT. This shape is what
        # lets the planner use the HNSW index — an approximate index can only
        # answer "nearest k", so it needs both the ordering and the limit.
        stmt = stmt.order_by(distance).limit(limit)

        rows = (await self._session.execute(stmt)).all()

        hits = [
            SearchHit(
                chunk_id=row.id,
                manual_id=row.manual_id,
                manual_title=row.title,
                page_number=row.page_number,
                content=row.content,
                similarity=1.0 - float(row.distance),
            )
            for row in rows
        ]

        # Threshold applied in Python, AFTER the limit, on purpose.
        #
        # Putting it in the WHERE clause would stop the index being usable:
        # HNSW answers "the nearest k", not "everything within a radius", so a
        # distance predicate forces a scan. Fetch k, then discard the weak
        # ones — k is small, so the filtering is free.
        return [hit for hit in hits if hit.similarity >= min_similarity]
