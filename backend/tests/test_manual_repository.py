"""Tests for the manual repository — the vector search and the recovery.

WHY THIS FILE EXISTS AT ALL, WHICH IS THE POINT OF IT

There was no test for manuals anywhere. Not for the repository, not for the
API. `search()` — the pgvector query, the joins, the READY filter, the
similarity floor — had never been executed by a test, through six phases of
work that depended on it.

That is why the deleted-asset bug survived: reaching it needs two features
exercised together (delete an asset, then ask a question), and nothing
exercised even one of them at this level.

NO EMBEDDING MODEL IS LOADED HERE, deliberately. The vectors are written by
hand. Running the real model would make these tests slow, make them depend on
a ~130MB download, and make them WORSE at finding query bugs — because a
failure could then be the model, the query, or the interaction, and you would
have to work out which. Hand-written orthogonal vectors make the expected
ordering arithmetic rather than empirical.
"""

import pytest
from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset, AssetCriticality, AssetStatus, AssetType
from app.models.manual import Manual, ManualChunk, ManualStatus
from app.models.user import User, UserRole
from app.repositories.manual import ManualRepository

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


async def seed(
    session: AsyncSession,
    *,
    tag: str,
    status: ManualStatus = ManualStatus.READY,
    deleted: bool = False,
    axis: int = 0,
) -> tuple[Asset, Manual]:
    """One asset, one manual, one chunk — the smallest searchable unit."""
    user = User(
        email=f"{tag.lower()}@example.com",
        full_name="Test Uploader",
        # The column is `password_hash`, not `hashed_password` — named that
        # way deliberately so nothing in the codebase reads as though it holds
        # a password.
        password_hash="x" * 60,
        role=UserRole.SUPERVISOR,
        is_active=True,
    )
    session.add(user)
    await session.flush()

    asset = Asset(
        tag=tag,
        name=f"Asset {tag}",
        asset_type=AssetType.PUMP,
        status=AssetStatus.OPERATIONAL,
        criticality=AssetCriticality.MEDIUM,
        location="Test Bay",
    )
    session.add(asset)
    await session.flush()

    manual = Manual(
        asset_id=asset.id,
        title=f"{tag} Manual",
        original_filename="manual.pdf",
        stored_filename=f"{tag}.pdf",
        content_hash=tag.lower() * 4,
        byte_size=1024,
        page_count=1,
        status=status,
        uploaded_by_id=user.id,
    )
    session.add(manual)
    await session.flush()

    session.add(
        ManualChunk(
            manual_id=manual.id,
            asset_id=asset.id,
            chunk_index=0,
            page_number=1,
            content=f"Bearing limits for {tag}.",
            embedding=vector(axis),
        )
    )
    await session.flush()

    if deleted:
        # SOFT delete, which is the only kind assets have. The row survives,
        # and the manuals foreign key is ondelete="RESTRICT" — so nothing
        # anywhere removes this manual or its chunks.
        # func.now(), not the string "now()" — a bound string parameter
        # against a timestamptz column is a database error, not a timestamp.
        await session.execute(
            update(Asset).where(Asset.id == asset.id).values(deleted_at=func.now())
        )
        await session.flush()

    return asset, manual


# --- The search -------------------------------------------------------------


async def test_finds_a_chunk_by_its_own_vector(db_session: AsyncSession) -> None:
    """The baseline. If this fails, nothing below means anything."""
    await seed(db_session, tag="PUMP-1", axis=0)

    hits = await ManualRepository(db_session).search(vector(0), limit=5)

    assert len(hits) == 1
    assert hits[0].similarity == pytest.approx(1.0)
    assert hits[0].manual_title == "PUMP-1 Manual"
    assert hits[0].page_number == 1


async def test_a_deleted_asset_is_not_searchable(db_session: AsyncSession) -> None:
    """THE BUG THIS FILE WAS WRITTEN FOR.

    Asset deletion is soft, and the manuals foreign key is RESTRICT, so a
    deleted asset keeps its manuals and its chunks forever. Without a filter
    they stayed indexed: /ask would ground an answer in documentation for
    equipment removed from the register, and cite a manual belonging to an
    asset the user cannot open.

    The control is the test above — the identical setup WITHOUT the delete
    returns a hit, so a failure here cannot be "the seed is broken".
    """
    await seed(db_session, tag="PUMP-2", axis=0, deleted=True)

    hits = await ManualRepository(db_session).search(vector(0), limit=5)

    assert hits == [], "a soft-deleted asset's manual is still being retrieved"


async def test_deleting_one_asset_does_not_hide_another(
    db_session: AsyncSession,
) -> None:
    """The filter must remove exactly the deleted asset's chunks.

    A predicate that accidentally excluded everything would pass the test
    above and be catastrophic. Asserting the survivor is what distinguishes
    'filtered correctly' from 'returns nothing'.
    """
    await seed(db_session, tag="PUMP-3", axis=0, deleted=True)
    await seed(db_session, tag="PUMP-4", axis=0)

    hits = await ManualRepository(db_session).search(vector(0), limit=5)

    assert [hit.manual_title for hit in hits] == ["PUMP-4 Manual"]


@pytest.mark.parametrize(
    "status", [ManualStatus.PENDING, ManualStatus.PROCESSING, ManualStatus.FAILED]
)
async def test_only_ready_manuals_are_searchable(
    db_session: AsyncSession, status: ManualStatus
) -> None:
    """A manual mid-ingestion has some chunks written and some not.

    Including it returns partial results that change between requests — an
    answer that is right, then wrong, then right, with nothing in any log.
    """
    await seed(db_session, tag="PUMP-5", axis=0, status=status)

    hits = await ManualRepository(db_session).search(vector(0), limit=5)

    assert hits == []


async def test_asset_filter_narrows_to_one_asset(db_session: AsyncSession) -> None:
    """Narrowing is not a performance nicety — a smaller corpus retrieves
    better passages, and better passages are what make the answer correct."""
    _, _ = await seed(db_session, tag="PUMP-6", axis=0)
    wanted, _ = await seed(db_session, tag="PUMP-7", axis=0)

    hits = await ManualRepository(db_session).search(
        vector(0), asset_id=wanted.id, limit=5
    )

    assert [hit.manual_title for hit in hits] == ["PUMP-7 Manual"]


async def test_similarity_floor_discards_weak_matches(
    db_session: AsyncSession,
) -> None:
    """A nearest-neighbour search always returns neighbours, however
    irrelevant. The floor is what turns 'no good answer' into an honest empty
    result rather than a confident wrong one."""
    await seed(db_session, tag="PUMP-8", axis=7)

    # Orthogonal to the stored vector, so similarity is 0.0.
    repository = ManualRepository(db_session)

    assert await repository.search(vector(0), min_similarity=0.6) == []
    # And the control: the same query with no floor DOES return it, proving
    # the empty result above came from the threshold and not from the setup.
    assert len(await repository.search(vector(0), min_similarity=0.0)) == 1


# --- Recovery ---------------------------------------------------------------


async def test_interrupted_manuals_are_failed_with_a_message(
    db_session: AsyncSession,
) -> None:
    """A manual stuck at PROCESSING is invisible work loss.

    BackgroundTasks has no durability: a crash or a redeploy mid-ingestion
    leaves the row there forever. The uploader assumes it worked, and every
    question it should answer comes back "not in the manuals".
    """
    _, manual = await seed(db_session, tag="PUMP-9", status=ManualStatus.PROCESSING)
    repository = ManualRepository(db_session)

    count = await repository.fail_interrupted("Interrupted by a restart.")
    await db_session.flush()
    await db_session.refresh(manual)

    assert count == 1
    assert manual.status is ManualStatus.FAILED
    assert manual.error_message == "Interrupted by a restart."


async def test_recovery_leaves_other_statuses_alone(
    db_session: AsyncSession,
) -> None:
    """A bulk UPDATE with a wrong predicate would fail every manual in the
    database on the next boot, and the symptom — everything suddenly
    unsearchable — looks nothing like the cause."""
    _, ready = await seed(db_session, tag="PUMP-A", status=ManualStatus.READY)
    _, pending = await seed(db_session, tag="PUMP-B", status=ManualStatus.PENDING)
    repository = ManualRepository(db_session)

    count = await repository.fail_interrupted("Interrupted.")
    await db_session.flush()
    await db_session.refresh(ready)
    await db_session.refresh(pending)

    assert count == 0
    assert ready.status is ManualStatus.READY
    assert pending.status is ManualStatus.PENDING


async def test_recovery_is_safe_to_run_twice(db_session: AsyncSession) -> None:
    """It runs on every boot, and a container restart loop would run it
    repeatedly. The second call must be a no-op rather than re-stamping rows
    that were already dealt with."""
    await seed(db_session, tag="PUMP-C", status=ManualStatus.PROCESSING)
    repository = ManualRepository(db_session)

    assert await repository.fail_interrupted("Interrupted.") == 1
    assert await repository.fail_interrupted("Interrupted.") == 0
