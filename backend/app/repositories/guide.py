"""Guide and chunk data access, including the two searches."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from sqlalchemy import (
    ColumnElement,
    Select,
    Text,
    cast,
    func,
    null,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.guide import Guide, GuideChunk, GuideStatus
from app.models.service import Service


@dataclass(frozen=True)
class SearchHit:
    """One retrieved chunk with its relevance score.

    A plain dataclass rather than an ORM object, because a similarity score
    is not a column — it is computed per query. Returning ORM instances would
    leave nowhere to put it, and bolting an attribute onto a mapped object at
    runtime is the kind of cleverness that breaks silently later.
    """

    chunk_id: int
    guide_id: int
    guide_title: str
    page_number: int | None
    section: str | None
    content: str
    #: How close it is to the question. None if nobody searched for it: it was
    #: read because the rest of its guide was found. See whole_guides below.
    similarity: float | None


class GuideRepository:
    """Query and persist guides and their chunks. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- Guides ------------------------------------------------------------

    async def get_by_id(self, guide_id: int) -> Guide | None:
        return await self._session.get(Guide, guide_id)

    async def get_by_hash(self, service_id: int, content_hash: str) -> Guide | None:
        """Deduplication lookup, before we spend anything on processing."""
        result = await self._session.execute(
            select(Guide).where(
                Guide.service_id == service_id, Guide.content_hash == content_hash
            )
        )
        return result.scalar_one_or_none()

    async def list_for_service(self, service_id: int) -> Sequence[Guide]:
        result = await self._session.execute(
            select(Guide)
            .where(Guide.service_id == service_id)
            .order_by(Guide.created_at.desc(), Guide.id.desc())
        )
        return result.scalars().all()

    async def find_by_name(
        self, names: Sequence[str], *, service_id: int
    ) -> dict[str, Guide]:
        """For each of these names, the guide that is called like that.

        Runbooks are named after the alert they are for, so this needs no search
        and no AI, and the answer is never merely similar. Names without a guide
        are left out.

        `service_id` only decides between two guides with the same name. An alert
        about checkout may be explained in a guide of what checkout runs on.
        """
        wanted = func.unnest(cast(names, ARRAY(Text))).column_valued("wanted")
        rows = await self._session.execute(
            select(wanted, Guide)
            .distinct(wanted)
            .join(Guide, self._bare(Guide.title) == self._bare(wanted))
            .join(Service, Service.id == Guide.service_id)
            .where(Guide.status == GuideStatus.READY, Service.deleted_at.is_(None))
            .order_by(wanted, (Guide.service_id == service_id).desc(), Guide.id.desc())
        )
        return {name: guide for name, guide in rows}

    def add(self, guide: Guide) -> Guide:
        self._session.add(guide)
        return guide

    # --- Chunks -------------------------------------------------------------

    def add_chunks(self, chunks: Sequence[GuideChunk]) -> None:
        """Stage many chunks at once.

        add_all rather than a loop of add(): it is one bulk operation for the
        unit of work instead of N, and SQLAlchemy can then batch the INSERTs.
        """
        self._session.add_all(chunks)

    async def count_chunks(self, guide_id: int) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(GuideChunk)
            .where(GuideChunk.guide_id == guide_id)
        )
        return result.scalar_one()

    # --- The queue ----------------------------------------------------------

    async def claim_next(self) -> int | None:
        """Move the oldest PENDING guide to PROCESSING. None if there is none.

        One UPDATE, so a guide is never picked without also being marked.

        Oldest by updated_at, not created_at. A guide that failed last week
        and was uploaded again just now joins the back of the queue instead of
        jumping ahead of everyone who was already waiting.
        """
        oldest = (
            select(Guide.id)
            .where(Guide.status == GuideStatus.PENDING)
            .order_by(Guide.updated_at, Guide.id)
            .limit(1)
            .scalar_subquery()
        )
        result = await self._session.execute(
            update(Guide)
            .where(Guide.id == oldest)
            .values(status=GuideStatus.PROCESSING)
            .returning(Guide.id)
        )
        return result.scalar_one_or_none()

    # --- Recovery -----------------------------------------------------------

    async def fail_interrupted(self, message: str) -> int:
        """Mark every guide stuck in PROCESSING as FAILED. Returns the count.

        A guide reaches PROCESSING and stays there if the worker dies halfway
        — a crash, a `docker compose down`, a power cut. Nothing else would
        ever move it on: it sits there forever, the uploader assumes it
        worked, and every question it should have answered comes back "not in
        the guides" with no way to connect the two.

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
            update(Guide)
            .where(Guide.status == GuideStatus.PROCESSING)
            .values(status=GuideStatus.FAILED, error_message=message)
        )
        return result.rowcount or 0

    async def claim_failed(self, guide_id: int) -> bool:
        """Move one FAILED guide back to PENDING. False if it was not failed.

        ONE CONDITIONAL UPDATE, not a read followed by a write. Two people
        retrying the same file at once would both read "failed" and both queue
        it, and the guide would end up with every chunk stored twice. Here
        the database lets exactly one of them through.
        """
        result = await self._session.execute(
            update(Guide)
            .where(Guide.id == guide_id, Guide.status == GuideStatus.FAILED)
            .values(status=GuideStatus.PENDING, error_message=None)
        )
        return bool(result.rowcount)

    # --- The two searches ---------------------------------------------------

    async def search_by_meaning(
        self,
        embedding: list[float],
        *,
        service_id: int | None = None,
        limit: int,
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
        """
        distance = GuideChunk.embedding.cosine_distance(embedding)

        # AN INDEX CAN COME BACK EMPTY-HANDED ALTHOUGH THE TABLE IS FULL.
        #
        # It picks the 40 nearest chunks of everything there is, and only then
        # are the ones dropped that _searchable does not allow. With 20,000
        # chunks in fifty services, asking for the best five of ONE service
        # returned two, one or none, and /ask said the guides did not cover it.
        if service_id is not None:
            # So inside one service the index is not used. There are a few
            # hundred chunks at most, comparing with all of them takes a few
            # milliseconds, and nothing gets missed. "+ 0" is what tells the
            # planner: an index can only sort by the exact expression that it
            # was built for.
            nearest_first = distance + 0
        else:
            # Across all services the index is needed, but it has to keep
            # looking until there are enough. LOCAL means until the end of this
            # transaction, so it does not leak to whoever gets the connection
            # next. Needs pgvector 0.8.
            await self._session.execute(
                text("SET LOCAL hnsw.iterative_scan = strict_order")
            )
            # ORDER BY the distance expression, then LIMIT. This shape is what
            # lets the planner use the HNSW index — an approximate index can
            # only answer "nearest k", so it needs both the ordering and the
            # limit.
            nearest_first = distance

        return await self._hits(
            self._searchable(distance, service_id)
            .order_by(nearest_first)
            .limit(limit)
        )

    async def search_by_words(
        self,
        words: str,
        embedding: list[float],
        *,
        service_id: int | None = None,
        limit: int,
    ) -> list[SearchHit]:
        """Chunks that contain words from the question, best match first.

        EVERY WORD COUNTS AND NO WORD IS REQUIRED. The usual plainto_tsquery
        joins them with AND, and no paragraph contains every single word of
        "why does my pod keep crashing since the update". Joined with OR, a
        chunk with more of them, and more often, ranks higher.

        The words come out of to_tsvector, the same function that indexed the
        text, so both sides are stemmed and stripped of "the" and "my" alike.
        quote_literal is what makes it safe to build a query out of them.

        `embedding` does not influence the order. It is only here because the
        caller needs to know how similar in MEANING each of these is.
        """
        found = func.unnest(func.to_tsvector("english", words)).table_valued(
            "lexeme", "positions", "weights"
        )
        any_of_them = select(
            cast(
                func.string_agg(func.quote_literal(found.c.lexeme), " | "), TSQUERY
            )
        ).scalar_subquery()

        # 1 = divide by the logarithm of the length. Without it a long chunk
        # wins by having room for more words.
        rank = func.ts_rank(GuideChunk.search_vector, any_of_them, 1)

        return await self._hits(
            self._searchable(
                GuideChunk.embedding.cosine_distance(embedding), service_id
            )
            .where(GuideChunk.search_vector.op("@@")(any_of_them))
            .order_by(rank.desc(), GuideChunk.id)
            .limit(limit)
        )

    async def whole_guides(
        self, guide_ids: Collection[int], *, max_chars: int
    ) -> list[SearchHit]:
        """Every chunk of those guides that are no longer than `max_chars`.

        In reading order. A longer guide is left out altogether.
        """
        short = (
            select(GuideChunk.guide_id)
            .where(GuideChunk.guide_id.in_(guide_ids))
            .group_by(GuideChunk.guide_id)
            .having(func.sum(func.length(GuideChunk.content)) <= max_chars)
        )
        return await self._hits(
            self._searchable(null(), None)
            .where(GuideChunk.guide_id.in_(short))
            .order_by(GuideChunk.guide_id, GuideChunk.chunk_index)
        )

    @staticmethod
    def _bare(name: ColumnElement[str]) -> ColumnElement[str]:
        """Without capitals, spaces and punctuation, so that a guide called
        "Kube pod crash looping" is the one for `KubePodCrashLooping`."""
        return func.regexp_replace(func.lower(name), "[[:space:][:punct:]]", "", "g")

    @staticmethod
    def _searchable(distance: ColumnElement, service_id: int | None) -> Select:
        """Every chunk that may be shown to somebody, before any searching.

        ONE PLACE FOR THESE RULES, because both searches need the same ones. A
        chunk that one of them hides and the other finds is not hidden.
        """
        stmt = (
            select(
                GuideChunk.id,
                GuideChunk.guide_id,
                # Joined rather than fetched per hit afterwards, which would be
                # a small N+1. A citation needs the title.
                Guide.title,
                GuideChunk.page_number,
                GuideChunk.section,
                GuideChunk.content,
                distance.label("distance"),
            )
            .join(Guide, Guide.id == GuideChunk.guide_id)
            # THE SECOND JOIN EXISTS BECAUSE OF A REAL BUG.
            #
            # Service deletion is SOFT — the row survives with deleted_at set —
            # and the foreign key here is ondelete="RESTRICT", so nothing ever
            # removes a deleted service's guides. Without this predicate they
            # stayed indexed and searchable: /ask would ground an answer in
            # documentation for something that no longer exists, and cite
            # a guide belonging to a service the user can no longer open.
            #
            # It never showed up in use because reaching it needs two features
            # exercised together — delete a service, THEN ask a question — and
            # nothing tested this query at all until now.
            .join(Service, Service.id == GuideChunk.service_id)
            # Only search what finished processing. A guide mid-ingestion has
            # some chunks written and some not; including it would return
            # partial results that silently change between requests.
            .where(Guide.status == GuideStatus.READY)
            .where(Service.deleted_at.is_(None))
        )

        if service_id is not None:
            # Filters on the DENORMALISED column, so no extra join is needed
            # to narrow before the vector comparison.
            stmt = stmt.where(GuideChunk.service_id == service_id)
        return stmt

    async def _hits(self, stmt: Select) -> list[SearchHit]:
        return [
            SearchHit(
                chunk_id=row.id,
                guide_id=row.guide_id,
                guide_title=row.title,
                page_number=row.page_number,
                section=row.section,
                content=row.content,
                similarity=None if row.distance is None else 1.0 - row.distance,
            )
            for row in await self._session.execute(stmt)
        ]
