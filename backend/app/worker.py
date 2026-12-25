"""The worker: turns uploaded manuals into searchable passages.

    python -m app.worker

WHY THIS IS ITS OWN PROCESS

Reading and embedding a PDF is seconds to minutes of CPU work. It used to run
inside the web server, through FastAPI's BackgroundTasks, and that cost two
things:

  * EVERYONE ELSE WAITED. pypdf is plain Python, so while it read a 300-page
    PDF the server could do nothing else. Even /health took 1.3 seconds.
  * WORK WAS LOST. The queue lived in memory. A manual still waiting when the
    server stopped stayed "queued" for good, and uploading it again was
    refused as a duplicate.

THE QUEUE IS THE manuals TABLE

A row with status PENDING is a job. The upload commits that row anyway, so a
job survives any restart, and there is no Redis or Celery to run, watch or
explain. The price is asking the database for work once a second.

ONE WORKER AT A TIME, ENFORCED BY POSTGRES

A worker first takes a lock that Postgres keeps for it (see app/db/lock.py). A
second worker waits. If the first one dies, even from `kill -9` or a power
cut, its connection closes, Postgres lets go of the lock, and the next worker
takes over.

That is also what makes cleaning up safe. Whoever holds the lock knows that
nobody else is working, so a manual still marked PROCESSING was abandoned.
"""

import asyncio
import contextlib
import logging
import signal

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.lock import ProcessLock, process_lock
from app.db.session import dispose_engine, get_engine, get_sessionmaker
from app.repositories.asset import AssetRepository
from app.repositories.manual import ManualRepository
from app.services.embedding import get_embedding_model
from app.services.manual import ManualService

# Named explicitly: under `python -m`, __name__ is "__main__".
logger = logging.getLogger("app.worker")

#: The name of the lock. The number itself means nothing.
WORKER_LOCK = 7_300_101

#: How long to wait before looking for work again when there was none.
POLL_SECONDS = 1.0

#: How long to wait after an error, such as the database being away.
RETRY_SECONDS = 5.0

INTERRUPTED_MESSAGE = (
    "Processing was interrupted by a restart. Upload the file again."
)


async def run(stop: asyncio.Event) -> None:
    """Work until asked to stop. Losing the database is a pause, not the end.

    Containers start in parallel and databases restart. A worker that exits on
    its first error turns a ten-second blip into uploads that sit in the queue
    until somebody notices.
    """
    while not stop.is_set():
        try:
            await _work(stop)
        except Exception:  # noqa: BLE001 - logged, then tried again
            logger.exception("Worker error; trying again in %s s", RETRY_SECONDS)
            await _sleep(stop, RETRY_SECONDS)


async def _work(stop: asyncio.Event) -> None:
    """Take the lock, clean up after a dead worker, then empty the queue."""
    async with process_lock(WORKER_LOCK) as lock:
        if not await _wait_for(lock, stop):
            return

        await fail_abandoned()
        logger.info("Worker ready")

        while not stop.is_set():
            # After a database restart the lock is gone, and another worker
            # may already have it. Raising here sends us back to ask again.
            await lock.ensure_held()

            if not await process_next():
                await _sleep(stop, POLL_SECONDS)


async def _wait_for(lock: ProcessLock, stop: asyncio.Event) -> bool:
    """Wait until this is the only worker. False if asked to stop first."""
    waiting = False
    while not stop.is_set():
        if await lock.try_acquire():
            return True
        if not waiting:
            logger.info("Another worker is running; waiting to take over")
            waiting = True
        await _sleep(stop, POLL_SECONDS)
    return False


async def fail_abandoned() -> None:
    """Fail every manual that a worker started and never finished.

    Only safe while holding the lock. See ManualRepository.fail_interrupted
    for why these are failed rather than tried again.
    """
    async with get_sessionmaker()() as session:
        count = await ManualRepository(session).fail_interrupted(
            INTERRUPTED_MESSAGE
        )
        await session.commit()

    if count:
        # WARNING, not INFO: work was lost, and the person who uploaded it has
        # not been told.
        logger.warning("Marked %s interrupted manual(s) as failed", count)


async def process_next() -> bool:
    """Index the oldest queued manual. False if the queue was empty."""
    async with get_sessionmaker()() as session:
        service = ManualService(
            ManualRepository(session),
            AssetRepository(session),
            get_embedding_model(),
            session,
            get_settings(),
        )

        manual_id = await service.claim_next()
        if manual_id is None:
            return False

        try:
            await service.process(manual_id)
        except Exception:  # noqa: BLE001 - process() has logged and recorded it
            # ONE BAD PDF MUST NOT STOP THE QUEUE.
            #
            # Normally there is nothing left to do: the row already says FAILED
            # and why. But if recording that is what went wrong, the row still
            # says PROCESSING, and nothing would ever pick it up again.
            await fail_abandoned()

        return True


async def _sleep(stop: asyncio.Event, seconds: float) -> None:
    """Sleep, but wake at once when asked to stop."""
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(stop.wait(), timeout=seconds)


def _stop_on_signal(stop: asyncio.Event) -> None:
    """On Ctrl+C or `docker compose stop`, finish the current manual and exit."""
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stop.set)
        except NotImplementedError:
            # Windows event loops do not support add_signal_handler.
            signal.signal(
                signum, lambda *_: loop.call_soon_threadsafe(stop.set)
            )


async def main() -> None:
    # DB_ECHO is for reading the SQL behind a request. Here it would print the
    # same "any work?" query every second and bury everything worth reading.
    get_engine().echo = False

    stop = asyncio.Event()
    _stop_on_signal(stop)
    try:
        await run(stop)
    finally:
        await dispose_engine()
        logger.info("Worker stopped")


if __name__ == "__main__":
    configure_logging()
    asyncio.run(main())
