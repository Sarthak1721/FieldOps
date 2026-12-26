"""Tests for the guide repository — the two searches and the recovery.

WHY THIS FILE EXISTS AT ALL, WHICH IS THE POINT OF IT

There was no test for guides anywhere. Not for the repository, not for the
API. `search()` — the pgvector query, the joins, the READY filter, the
similarity floor — had never been executed by a test, through six phases of
work that depended on it.

That is why the deleted-service bug survived: reaching it needs two features
exercised together (delete a service, then ask a question), and nothing
exercised even one of them at this level.

NO EMBEDDING MODEL IS LOADED HERE, deliberately. The vectors are written by
hand. Running the real model would make these tests slow, make them depend on
a ~130MB download, and make them WORSE at finding query bugs — because a
failure could then be the model, the query, or the interaction, and you would
have to work out which. Hand-written orthogonal vectors make the expected
ordering arithmetic rather than empirical.
"""

import math
import random
from collections.abc import Sequence

import pytest
from sqlalchemy import func, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.guide import Guide, GuideChunk, GuideStatus
from app.models.service import Service, ServiceCriticality, ServiceStatus, ServiceType
from app.models.user import User, UserRole
from app.repositories.guide import GuideRepository, SearchHit

pytestmark = pytest.mark.integration

DIMENSIONS = 384


def vector(index: int) -> list[float]:
    """A unit vector along one axis.

    Orthogonal to every other one, so cosine similarity is 1.0 against itself
    and 0.0 against any other. That makes "which chunk should rank first" a
    fact rather than an observation about a particular model's geometry.
    """
    values = [0.0] * DIMENSIONS
    values[index] = 1.0
    return values


def crowd(size: int, *, similarity: float) -> list[list[float]]:
    """Vectors that are all this similar to vector(0), and otherwise random.

    Not a neat pattern, because the index finds its way from one vector to the
    next nearest. If they are all equally far apart, there is no way to find.
    """
    dice = random.Random(size)
    vectors = []
    for _ in range(size):
        rest = [dice.gauss(0, 1) for _ in range(DIMENSIONS - 1)]
        scale = math.sqrt((1 - similarity**2) / sum(value**2 for value in rest))
        vectors.append([similarity, *(value * scale for value in rest)])
    return vectors


async def seed(
    session: AsyncSession,
    *,
    slug: str,
    status: GuideStatus = GuideStatus.READY,
    deleted: bool = False,
    axis: int = 0,
    chunks: Sequence[str] = ("Disk limits.",),
    embeddings: Sequence[list[float]] | None = None,
) -> tuple[Service, Guide]:
    """One service and one guide with, unless told otherwise, one chunk."""
    embeddings = embeddings or [vector(axis)] * len(chunks)
    user = User(
        email=f"{slug.lower()}@example.com",
        full_name="Test Uploader",
        # The column is `password_hash`, not `hashed_password` — named that
        # way deliberately so nothing in the codebase reads as though it holds
        # a password.
        password_hash="x" * 60,
        role=UserRole.LEAD,
        is_active=True,
    )
    session.add(user)
    await session.flush()

    service = Service(
        slug=slug,
        name=f"Service {slug}",
        service_type=ServiceType.API,
        status=ServiceStatus.HEALTHY,
        criticality=ServiceCriticality.MEDIUM,
        team="Platform",
    )
    session.add(service)
    await session.flush()

    guide = Guide(
        service_id=service.id,
        title=f"{slug} Guide",
        original_filename="guide.pdf",
        stored_filename=f"{slug}.pdf",
        content_hash=slug.lower() * 4,
        byte_size=1024,
        page_count=1,
        status=status,
        uploaded_by_id=user.id,
    )
    session.add(guide)
    await session.flush()

    session.add_all(
        GuideChunk(
            guide_id=guide.id,
            service_id=service.id,
            chunk_index=index,
            page_number=1,
            section="Mitigation",
            content=content,
            heading=guide.title,
            embedding=embedding,
        )
        for index, (content, embedding) in enumerate(
            zip(chunks, embeddings, strict=True)
        )
    )
    await session.flush()

    if deleted:
        # SOFT delete, which is the only kind services have. The row survives,
        # and the guides foreign key is ondelete="RESTRICT" — so nothing
        # anywhere removes this guide or its chunks.
        # func.now(), not the string "now()" — a bound string parameter
        # against a timestamptz column is a database error, not a timestamp.
        await session.execute(
            update(Service)
            .where(Service.id == service.id)
            .values(deleted_at=func.now())
        )
        await session.flush()

    return service, guide


async def every_way_in(
    session: AsyncSession, guide: Guide
) -> dict[str, list[SearchHit]]:
    """All the queries that hand out a guide's text.

    Together, because a rule that one of them forgets is not a rule. The guide
    is asked for in a way that must find it if it may be found at all.
    """
    repository = GuideRepository(session)
    return {
        "by meaning": await repository.search_by_meaning(vector(0), limit=5),
        "by words": await repository.search_by_words("disk", vector(0), limit=5),
        "whole": await repository.whole_guides([guide.id], max_chars=5000),
    }


# --- What may be found ------------------------------------------------------


async def test_a_guide_can_be_found_in_every_way(db_session: AsyncSession) -> None:
    """The baseline. If this fails, nothing below means anything."""
    _, guide = await seed(db_session, slug="api-1")

    found = await every_way_in(db_session, guide)

    for way, hits in found.items():
        assert [hit.content for hit in hits] == ["Disk limits."], way
        assert hits[0].guide_title == "api-1 Guide", way
        assert hits[0].page_number == 1, way
        assert hits[0].section == "Mitigation", way
    assert found["by meaning"][0].similarity == pytest.approx(1.0)
    assert found["by words"][0].similarity == pytest.approx(1.0)
    assert found["whole"][0].similarity is None, "nobody asked how similar it is"


async def test_a_deleted_service_is_not_searchable(db_session: AsyncSession) -> None:
    """THE BUG THIS FILE WAS WRITTEN FOR.

    Service deletion is soft, and the guides foreign key is RESTRICT, so a
    deleted service keeps its guides and its chunks forever. Without a filter
    they stayed indexed: /ask would ground an answer in documentation for
    something that no longer exists, and cite a guide belonging to a service
    the user cannot open.

    The control is the test above — the identical setup WITHOUT the delete
    returns a hit, so a failure here cannot be "the seed is broken".
    """
    _, guide = await seed(db_session, slug="api-2", deleted=True)

    found = await every_way_in(db_session, guide)

    assert found == {"by meaning": [], "by words": [], "whole": []}


async def test_deleting_one_service_does_not_hide_another(
    db_session: AsyncSession,
) -> None:
    """The filter must remove exactly the deleted service's chunks.

    A predicate that accidentally excluded everything would pass the test
    above and be catastrophic. Asserting the survivor is what distinguishes
    'filtered correctly' from 'returns nothing'.
    """
    await seed(db_session, slug="api-3", deleted=True)
    _, survivor = await seed(db_session, slug="api-4")

    found = await every_way_in(db_session, survivor)

    for way, hits in found.items():
        assert [hit.guide_title for hit in hits] == ["api-4 Guide"], way


@pytest.mark.parametrize(
    "status", [GuideStatus.PENDING, GuideStatus.PROCESSING, GuideStatus.FAILED]
)
async def test_only_ready_guides_are_searchable(
    db_session: AsyncSession, status: GuideStatus
) -> None:
    """A guide mid-ingestion has some chunks written and some not.

    Including it returns partial results that change between requests — an
    answer that is right, then wrong, then right, with nothing in any log.
    """
    _, guide = await seed(db_session, slug="api-5", status=status)

    found = await every_way_in(db_session, guide)

    assert found == {"by meaning": [], "by words": [], "whole": []}


async def test_service_filter_narrows_to_one_service(db_session: AsyncSession) -> None:
    """Narrowing is not a performance nicety — a smaller corpus retrieves
    better passages, and better passages are what make the answer correct."""
    await seed(db_session, slug="api-6")
    wanted, _ = await seed(db_session, slug="api-7")
    repository = GuideRepository(db_session)

    by_meaning = await repository.search_by_meaning(
        vector(0), service_id=wanted.id, limit=5
    )
    by_words = await repository.search_by_words(
        "disk", vector(0), service_id=wanted.id, limit=5
    )

    assert [hit.guide_title for hit in by_meaning] == ["api-7 Guide"]
    assert [hit.guide_title for hit in by_words] == ["api-7 Guide"]


async def force_the_vector_index(session: AsyncSession) -> None:
    """Make Postgres search the way it does once there are thousands of guides.

    For a small table it does not bother with the index, and the two tests
    below would pass without the code they are about.

    Rebuilt first, because every test rolls back and leaves its rows behind in
    the index. Both of these are undone with the rest of the transaction.
    """
    await session.execute(text("REINDEX INDEX ix_guide_chunks_embedding_hnsw"))
    for other_plan in ("enable_seqscan", "enable_bitmapscan", "enable_sort"):
        await session.execute(text(f"SET LOCAL {other_plan} = off"))


async def test_other_services_cannot_crowd_out_the_one_that_was_asked_about(
    db_session: AsyncSession,
) -> None:
    """REGRESSION TEST for a bug that only shows once there are many guides.

    The vector index picks its 40 nearest chunks first, and the filter comes
    second. When those 40 all belong to somebody else, a search in one service
    came back empty, and /ask said that the guides did not cover it.
    """
    await seed(
        db_session,
        slug="api-8",
        chunks=["Closer."] * 60,
        embeddings=crowd(60, similarity=0.9),
    )
    wanted, _ = await seed(
        db_session,
        slug="api-9",
        chunks=["Mine."] * 5,
        embeddings=crowd(5, similarity=0.7),
    )
    await force_the_vector_index(db_session)

    hits = await GuideRepository(db_session).search_by_meaning(
        vector(0), service_id=wanted.id, limit=5
    )

    assert [hit.content for hit in hits] == ["Mine."] * 5


async def test_a_deleted_service_cannot_crowd_out_the_others(
    db_session: AsyncSession,
) -> None:
    """The same bug from the other side. Its chunks are still in the index, and
    as long as they were nearer, nothing else was found in any service."""
    await seed(
        db_session,
        slug="gone",
        chunks=["Gone."] * 60,
        embeddings=crowd(60, similarity=0.9),
        deleted=True,
    )
    await seed(
        db_session,
        slug="alive",
        chunks=["Alive."] * 5,
        embeddings=crowd(5, similarity=0.7),
    )
    await force_the_vector_index(db_session)

    hits = await GuideRepository(db_session).search_by_meaning(vector(0), limit=5)

    assert [hit.content for hit in hits] == ["Alive."] * 5


# --- The search by words ----------------------------------------------------


async def test_a_chunk_with_more_of_the_words_ranks_higher(
    db_session: AsyncSession,
) -> None:
    """And no word is required: neither chunk contains "why" or "today"."""
    await seed(
        db_session,
        slug="api-10",
        chunks=["The database restarts.", "The database runs out of connections."],
    )

    hits = await GuideRepository(db_session).search_by_words(
        "why is the database out of connections today?", vector(0), limit=5
    )

    assert [hit.content for hit in hits] == [
        "The database runs out of connections.",
        "The database restarts.",
    ]


async def test_words_match_in_any_grammatical_form(db_session: AsyncSession) -> None:
    await seed(db_session, slug="api-11", chunks=["Pods that keep crashing."])

    hits = await GuideRepository(db_session).search_by_words(
        "a pod crashed", vector(0), limit=5
    )

    assert len(hits) == 1


async def test_the_name_of_a_guide_counts_for_more_than_its_text(
    db_session: AsyncSession,
) -> None:
    """Guides mention each other. "See also the guide for etcd" must not beat
    the guide for etcd."""
    await seed(db_session, slug="redis", chunks=["See the etcd guide about etcd."])
    await seed(db_session, slug="etcd", chunks=["Restart one member at a time."])

    hits = await GuideRepository(db_session).search_by_words(
        "etcd", vector(0), limit=5
    )

    assert [hit.guide_title for hit in hits] == ["etcd Guide", "redis Guide"]


@pytest.mark.parametrize(
    "question",
    [
        "the and of",                          # nothing left after stop words
        "??? !!!",                             # no words at all
        "it's 100% \\ full & 'quoted' | (a:b*) <-> !c",
        "\\'; DROP TABLE users; --",
        "https://grafana.example.com/d/abc:xyz?a=1&b=2",   # one word, with a colon
        "\u0915\u094d\u092f\u093e \u6545\u969c \U0001f525",
    ],
)
async def test_a_question_is_never_a_syntax_error(
    question: str, db_session: AsyncSession
) -> None:
    """The query is built from what somebody typed, and in Postgres' query
    language & | ! ( ) : * and quotes all mean something."""
    await seed(db_session, slug="api-12")

    hits = await GuideRepository(db_session).search_by_words(
        question, vector(0), limit=5
    )

    assert hits == []


# --- Reading a whole guide --------------------------------------------------


async def test_a_long_guide_is_not_read_whole(db_session: AsyncSession) -> None:
    """All of a 200-page guide does not fit into a question. The limit is for
    each guide by itself, not for all of them together."""
    _, short = await seed(db_session, slug="api-13", chunks=["a" * 60, "b" * 40])
    _, long = await seed(db_session, slug="api-14", chunks=["c" * 60, "d" * 41])

    pieces = await GuideRepository(db_session).whole_guides(
        [long.id, short.id], max_chars=100
    )

    assert [piece.content[0] for piece in pieces] == ["a", "b"]


# --- Recovery ---------------------------------------------------------------


async def test_interrupted_guides_are_failed_with_a_message(
    db_session: AsyncSession,
) -> None:
    """A guide stuck at PROCESSING is invisible work loss.

    If the worker dies halfway, the row stays there forever. The uploader
    assumes it worked, and every question it should answer comes back "not in
    the guides".
    """
    _, guide = await seed(db_session, slug="api-15", status=GuideStatus.PROCESSING)
    repository = GuideRepository(db_session)

    count = await repository.fail_interrupted("Interrupted by a restart.")
    await db_session.flush()
    await db_session.refresh(guide)

    assert count == 1
    assert guide.status is GuideStatus.FAILED
    assert guide.error_message == "Interrupted by a restart."


async def test_recovery_leaves_other_statuses_alone(
    db_session: AsyncSession,
) -> None:
    """A bulk UPDATE with a wrong predicate would fail every guide in the
    database on the next boot, and the symptom — everything suddenly
    unsearchable — looks nothing like the cause."""
    _, ready = await seed(db_session, slug="api-a", status=GuideStatus.READY)
    _, pending = await seed(db_session, slug="api-b", status=GuideStatus.PENDING)
    repository = GuideRepository(db_session)

    count = await repository.fail_interrupted("Interrupted.")
    await db_session.flush()
    await db_session.refresh(ready)
    await db_session.refresh(pending)

    assert count == 0
    assert ready.status is GuideStatus.READY
    assert pending.status is GuideStatus.PENDING


async def test_recovery_is_safe_to_run_twice(db_session: AsyncSession) -> None:
    """It runs on every boot, and a container restart loop would run it
    repeatedly. The second call must be a no-op rather than re-stamping rows
    that were already dealt with."""
    await seed(db_session, slug="api-c", status=GuideStatus.PROCESSING)
    repository = GuideRepository(db_session)

    assert await repository.fail_interrupted("Interrupted.") == 1
    assert await repository.fail_interrupted("Interrupted.") == 0
