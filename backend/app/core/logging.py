"""Logging setup.

`print()` is not logging. Logging has levels, timestamps, module names, and
can be redirected to a file / stdout / a log aggregator without touching
application code. Production debugging is 90% reading logs.

WHO IS ALLOWED TO CALL configure_logging()
------------------------------------------
Only an ENTRYPOINT: app/main.py, a CLI, a worker's __main__. Never
create_app(), and never library code.

Configuring the root logger is a PROCESS-WIDE side effect. `force=True` below
does not merely replace the root handlers — it CLOSES them. So anything that
had attached a handler loses it permanently.

We learned this the expensive way. configure_logging() used to be called from
create_app(), so the first application built in a pytest session tore out and
closed pytest's `caplog` handler, and every caplog assertion for the rest of
the run saw an empty string. The tests that broke had nothing to do with
logging; they broke because a new test file sorted alphabetically ahead of
them and happened to build an app first.

The rule that prevents the whole class of bug:

    BUILDING AN OBJECT MUST NOT RECONFIGURE THE PROCESS.

create_app() builds an object. main.py starts a process. The call belongs in
main.py.
"""

import logging
import sys
from logging.config import fileConfig

from app.core.config import get_settings

# The format string uses %-style placeholders that the stdlib fills in:
#   asctime  -> timestamp
#   levelname-> DEBUG/INFO/WARNING/...
#   name     -> which logger emitted it (usually the module path)
#   message  -> what you actually logged
_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# Guards against a second call silently discarding handlers installed since
# the first one. Module-level state is normally a smell; here it is exactly
# right, because the thing being guarded is itself process-global.
_configured = False


def configure_logging(*, force: bool = False) -> None:
    """Configure the ROOT logger. Call once, from an entrypoint.

    Every logger created with logging.getLogger(__name__) propagates its
    records up to the root logger, so configuring the root configures the
    whole application — including FastAPI's and uvicorn's loggers.

    Idempotent by default: a second call is a no-op. Pass force=True only if
    you genuinely intend to tear down whatever is currently attached.
    """
    global _configured
    if _configured and not force:
        return

    settings = get_settings()

    # StreamHandler(sys.stdout) = write logs to standard output.
    # In containers this is correct: the runtime (Docker, Kubernetes,
    # Render, ECS) collects stdout and ships it to the log system.
    # An app should never manage its own log files.
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(fmt=_LOG_FORMAT, datefmt=_DATE_FORMAT))

    root = logging.getLogger()
    root.setLevel(settings.LOG_LEVEL)

    # force=True removes AND CLOSES handlers installed by anything that
    # logged before us — uvicorn does. Without it you get every line printed
    # twice. With it, you must be certain nothing else needs its handler,
    # which is exactly why only an entrypoint may call this function.
    logging.basicConfig(handlers=[handler], force=True)

    _configured = True
    logging.getLogger(__name__).debug(
        "Logging configured at level %s", settings.LOG_LEVEL
    )


def configure_logging_from_file(config_file: str) -> None:
    """Apply a logging config from an ini file WITHOUT silencing other loggers.

    Used by alembic/env.py to honour the [logger_*] sections in alembic.ini.

    THE disable_existing_loggers=False IS THE ENTIRE POINT OF THIS FUNCTION.

    logging.config.fileConfig() defaults that flag to TRUE, which sets
    `disabled = True` on every logger that is not explicitly named in the ini
    file. A disabled logger does not emit — not filtered, not unhandled,
    silently dead. And it stays that way for the life of the process, because
    loggers are process-global singletons.

    The bug this caused: alembic.ini names only root, sqlalchemy and alembic.
    Running migrations therefore disabled `app.db.session` and every other
    application logger. In the test suite the fixture that migrates the test
    database ran first, so three unrelated tests in test_db_session.py then
    asserted on an empty caplog and failed — with nothing wrong in the code
    they were testing.

    Reproduced in isolation:

        before fileConfig: disabled = False
        after  fileConfig: disabled = True

    Passing False keeps existing loggers alive and applies only what the file
    actually configures. There is essentially never a good reason for a
    library or a subcommand to silence loggers it does not own.
    """
    fileConfig(config_file, disable_existing_loggers=False)


def reset_logging_state() -> None:
    """Clear the idempotence guard. For tests only.

    Without this, a test that wants to exercise configure_logging() twice
    would be blocked by state left behind by an earlier test.
    """
    global _configured
    _configured = False
