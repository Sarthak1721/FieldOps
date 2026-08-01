"""Logging setup.

`print()` is not logging. Logging has levels, timestamps, module names, and
can be redirected to a file / stdout / a log aggregator without touching
application code. Production debugging is 90% reading logs.
"""

import logging
import sys

from app.core.config import get_settings

# The format string uses %-style placeholders that the stdlib fills in:
#   asctime  -> timestamp
#   levelname-> DEBUG/INFO/WARNING/...
#   name     -> which logger emitted it (usually the module path)
#   message  -> what you actually logged
_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def configure_logging() -> None:
    """Configure the ROOT logger. Call exactly once, at startup.

    Every logger created with logging.getLogger(__name__) propagates its
    records up to the root logger, so configuring the root configures the
    whole application — including FastAPI's and uvicorn's loggers.
    """
    settings = get_settings()

    # StreamHandler(sys.stdout) = write logs to standard output.
    # In containers this is correct: the runtime (Docker, Kubernetes,
    # Render, ECS) collects stdout and ships it to the log system.
    # An app should never manage its own log files.
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(fmt=_LOG_FORMAT, datefmt=_DATE_FORMAT))

    root = logging.getLogger()
    root.setLevel(settings.LOG_LEVEL)

    # force=True removes handlers installed by anything that logged before
    # us (uvicorn does). Without it you get every line printed twice.
    logging.basicConfig(handlers=[handler], force=True)

    logging.getLogger(__name__).debug(
        "Logging configured at level %s", settings.LOG_LEVEL
    )
