"""The worker: what it picks up, what it cleans up, and who may run it.

Everything here is the real code, with two substitutions. Every session the
worker opens joins this test's transaction, so nothing outlives the test. And
the embedding model returns a constant vector, because downloading one would
make these tests slow without making them better.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import worker
from app.api import deps
from app.core.config import Settings, get_settings
from app.db.lock import process_lock
from app.models.asset import Asset, AssetCriticality, AssetStatus, AssetType
from app.models.manual import Manual, ManualStatus
from app.models.user import User, UserRole
from app.repositories.asset import AssetRepository
from app.repositories.manual import ManualRepository
from app.services.manual import ManualService
from tests.test_manual_upload import ConstantEmbeddings, tiny_pdf

pytestmark = pytest.mark.integration

Enqueue = Callable[..., Awaitable[Manual]]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return get_settings().model_copy(update={"UPLOAD_DIR": str(tmp_path)})


@pytest.fixture(autouse=True)
def isolated_worker(
    db_session: AsyncSession, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point the worker at this test's transaction and upload folder."""
    sessions = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    monkeypatch.setattr(worker, "get_sessionmaker", lambda: sessions)
    monkeypatch.setattr(worker, "get_embedding_model", ConstantEmbeddings)
    monkeypatch.setattr(worker, "get_settings", lambda: settings)


@pytest.fixture
async def enqueue(db_session: AsyncSession, settings: Settings) -> Enqueue:
    """Upload a PDF the way the API does, each one for a new asset."""
    service = ManualService(
        ManualRepository(db_session),
        AssetRepository(db_session),
        ConstantEmbeddings(),
        db_session,
        settings,
    )
    uploader = User(
        email="uploader@example.com",
        full_name="Test Uploader",
        password_hash="x" * 60,
        role=UserRole.SUPERVISOR,
        is_active=True,
    )
    db_session.add(uploader)

    async def _enqueue(tag: str, content: bytes | None = None) -> Manual:
        asset = Asset(
            tag=tag,
            name="Feed Pump",
            asset_type=AssetType.PUMP,
            status=AssetStatus.OPERATIONAL,
            criticality=AssetCriticality.MEDIUM,
            location="Test Bay",
        )
        db_session.add(asset)
        await db_session.flush()
        return await service.upload(
            asset.id,
            filename=f"{tag}.pdf",
            content=content or tiny_pdf(f"Manual for {tag}."),
            title=None,
            uploaded_by=uploader,
        )

    return _enqueue


async def status_of(session: AsyncSession, manual: Manual) -> ManualStatus:
    await session.refresh(manual)
    return manual.status


# --- Working through the queue ----------------------------------------------


async def test_a_queued_manual_becomes_searchable(
    enqueue: Enqueue, db_session: AsyncSession
) -> None:
    manual = await enqueue("PUMP-1")

    assert await worker.process_next() is True

    assert await status_of(db_session, manual) is ManualStatus.READY
    assert await ManualRepository(db_session).count_chunks(manual.id) == 1
    assert await worker.process_next() is False, "the queue should be empty now"


async def test_a_retried_manual_joins_the_back_of_the_queue(
    enqueue: Enqueue, db_session: AsyncSession
) -> None:
    """Sorting by when the row was created would let a file that failed last
    week, and was uploaded again just now, go ahead of everyone waiting."""
    retried = await enqueue("PUMP-1")
    waiting = await enqueue("PUMP-2")
    # now() is the same for every row in one transaction, so say it outright.
    await db_session.execute(
        update(Manual)
        .where(Manual.id == retried.id)
        .values(updated_at=datetime.now(timezone.utc) + timedelta(minutes=1))
    )

    await worker.process_next()

    assert await status_of(db_session, waiting) is ManualStatus.READY
    assert await status_of(db_session, retried) is ManualStatus.PENDING


async def test_one_bad_pdf_does_not_stop_the_queue(
    enqueue: Enqueue, db_session: AsyncSession
) -> None:
    broken = await enqueue("PUMP-1", b"%PDF-1.4\nthis is not a PDF")
    good = await enqueue("PUMP-2")

    assert await worker.process_next() is True
    assert await worker.process_next() is True

    assert await status_of(db_session, broken) is ManualStatus.FAILED
    assert broken.error_message
    assert await status_of(db_session, good) is ManualStatus.READY


async def test_a_failure_that_could_not_be_recorded_is_still_cleaned_up(
    enqueue: Enqueue, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """process() records its own failures. When recording is the thing that
    fails, the row still says PROCESSING, and the queue only looks at PENDING:
    it would show "Indexing" until the worker happened to restart."""
    manual = await enqueue("PUMP-1")

    async def lost_connection(self: ManualService, manual_id: int) -> None:
        raise ConnectionResetError("the database went away")

    monkeypatch.setattr(ManualService, "process", lost_connection)

    assert await worker.process_next() is True

    assert await status_of(db_session, manual) is ManualStatus.FAILED
    assert manual.error_message == worker.INTERRUPTED_MESSAGE


# --- Starting, stopping and surviving ---------------------------------------


async def test_starting_up_after_a_crash(
    enqueue: Enqueue, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REGRESSION TEST, and the whole reason for keeping the queue in Postgres.

    The half-finished manual is failed, so somebody can look at the file. The
    one still waiting used to stay "queued" for ever, and could not be
    uploaded again either. Now it is simply next.
    """
    half_done = await enqueue("PUMP-1")
    waiting = await enqueue("PUMP-2")
    half_done.status = ManualStatus.PROCESSING
    await db_session.commit()

    async def stop_when_idle(stop: asyncio.Event, seconds: float) -> None:
        stop.set()

    monkeypatch.setattr(worker, "_sleep", stop_when_idle)

    await asyncio.wait_for(worker.run(asyncio.Event()), timeout=10)

    assert await status_of(db_session, half_done) is ManualStatus.FAILED
    assert half_done.error_message == worker.INTERRUPTED_MESSAGE
    assert await status_of(db_session, waiting) is ManualStatus.READY


async def test_losing_the_database_does_not_end_the_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    async def fails_once(stop: asyncio.Event) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ConnectionRefusedError("the database is restarting")
        stop.set()

    monkeypatch.setattr(worker, "_work", fails_once)
    monkeypatch.setattr(worker, "RETRY_SECONDS", 0)

    await asyncio.wait_for(worker.run(asyncio.Event()), timeout=10)

    assert attempts == 2


async def test_a_second_worker_takes_over_when_the_first_is_gone() -> None:
    """Two workers cleaning up after "a dead worker" would fail each other's
    work. Nothing is tidied up between these two lines on purpose: closing the
    connection is all that a killed process does."""
    async with process_lock(1) as second:
        async with process_lock(1) as first:
            assert await first.try_acquire() is True
            assert await second.try_acquire() is False

        for _ in range(50):
            if await second.try_acquire():
                return
            await asyncio.sleep(0.05)
        pytest.fail("the lock outlived the connection that held it")


# --- The web server's side of it --------------------------------------------


async def test_uploading_only_queues_the_manual(
    supervisor_client: AsyncClient,
    db_session: AsyncSession,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REGRESSION TEST. Reading a 300-page PDF inside the web server froze
    every other request for more than a second, health checks included."""
    app = supervisor_client._transport.app
    app.dependency_overrides[get_settings] = lambda: settings

    class NobodyMayEmbedHere:
        def __getattr__(self, name: str) -> None:
            pytest.fail("the web server started processing the manual itself")

    monkeypatch.setattr(deps, "get_embedding_model", NobodyMayEmbedHere)
    asset = Asset(
        tag="PUMP-1",
        name="Feed Pump",
        asset_type=AssetType.PUMP,
        status=AssetStatus.OPERATIONAL,
        criticality=AssetCriticality.MEDIUM,
        location="Test Bay",
    )
    db_session.add(asset)
    await db_session.commit()

    response = await supervisor_client.post(
        f"/api/v1/assets/{asset.id}/manuals",
        files={"file": ("pump.pdf", tiny_pdf("Thermal limits."), "application/pdf")},
    )

    assert response.status_code == 202
    manual = await db_session.get(Manual, response.json()["id"])
    assert await status_of(db_session, manual) is ManualStatus.PENDING
