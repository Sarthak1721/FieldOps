"""Tests for logging configuration.

Logging config is PROCESS-GLOBAL state. When it goes wrong, the symptom shows
up in unrelated files and looks like a bug in whatever happened to run next.
That makes it exactly the kind of thing that needs explicit tests.
"""

import logging
from logging.config import fileConfig
from pathlib import Path

import pytest

from app.core.logging import (
    configure_logging,
    configure_logging_from_file,
    reset_logging_state,
)

ALEMBIC_INI = str(Path(__file__).resolve().parent.parent / "alembic.ini")

# A logger that alembic.ini does NOT name. That is the whole point: these are
# the loggers fileConfig silently disables by default.
APP_LOGGER = "app.db.session"


@pytest.fixture(autouse=True)
def restore_logger_state() -> None:
    """Undo damage to the shared logger, whatever a test does to it.

    Without this, a test that disables app.db.session would break every later
    test in the session — the precise failure mode being tested for.
    """
    logger = logging.getLogger(APP_LOGGER)
    was_disabled = logger.disabled
    yield
    logger.disabled = was_disabled
    reset_logging_state()


def test_plain_fileconfig_disables_application_loggers() -> None:
    """Documents the trap. This is stdlib behaviour, not our bug.

    Asserting on it means the test suite explains WHY
    configure_logging_from_file exists. If a future Python changed this
    default, this test would fail and tell us the workaround is obsolete.
    """
    logger = logging.getLogger(APP_LOGGER)
    logger.disabled = False

    fileConfig(ALEMBIC_INI)

    assert logger.disabled is True, (
        "Python changed the disable_existing_loggers default; "
        "configure_logging_from_file may no longer be necessary."
    )


def test_configure_logging_from_file_keeps_application_loggers_alive() -> None:
    """THE REGRESSION TEST.

    alembic/env.py runs this on every migration. When it disabled app.*
    loggers, three tests in test_db_session.py failed on an empty caplog —
    tests that had nothing to do with logging or migrations.
    """
    logger = logging.getLogger(APP_LOGGER)
    logger.disabled = False

    configure_logging_from_file(ALEMBIC_INI)

    assert logger.disabled is False


def test_application_logger_still_emits_after_alembic_config() -> None:
    """End-to-end version: the logger does not just look enabled, it works.

    `disabled is False` is the mechanism; actually producing a record is the
    behaviour we care about. Test the behaviour.

    NOTE we attach our own handler instead of using pytest's `caplog`, and
    the reason is itself worth knowing: fileConfig does TWO things. It sets
    `disabled` on unnamed loggers (fixed by disable_existing_loggers=False),
    and it REPLACES the root logger's handlers with the ones in the ini file.
    The second part is intended — alembic.ini asks for a stderr handler — but
    it means any handler attached beforehand, including caplog's, is gone.

    pytest re-attaches caplog's handler for each test item, so the real suite
    recovers between tests. Inside a single test it does not, which is why
    this one supplies its own sink.
    """
    configure_logging_from_file(ALEMBIC_INI)

    captured: list[logging.LogRecord] = []

    class _Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(record)

    logger = logging.getLogger(APP_LOGGER)
    handler = _Capture()
    logger.addHandler(handler)
    previous_level = logger.level
    logger.setLevel(logging.WARNING)

    try:
        logger.warning("canary")
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)

    assert any("canary" in record.getMessage() for record in captured)


def test_configure_logging_is_idempotent() -> None:
    """A second call must be a no-op, not another teardown.

    configure_logging uses basicConfig(force=True), which CLOSES the handlers
    it removes. Two entrypoints in one process would otherwise have the
    second one destroy the first one's handler.
    """
    reset_logging_state()
    configure_logging()
    first = list(logging.getLogger().handlers)

    configure_logging()

    assert list(logging.getLogger().handlers) == first
