"""ASGI entrypoint.

This module exists for one reason: to give uvicorn an importable application
object, so that `uvicorn app.main:app` works.

It is deliberately tiny. All construction logic lives in app/factory.py.
Importing THIS module starts configuring a process; importing app.factory does
not. Tests import the factory, never this file.

The division of labour:
    app/factory.py   defines create_app()          -> no side effects
    app/main.py      configures logging, calls it  -> side effects on purpose
"""

from app.core.logging import configure_logging
from app.factory import create_app

# Configure the root logger FIRST, so that anything create_app() logs during
# startup is formatted and routed correctly.
#
# This lives here, in the entrypoint, and not inside create_app(). Logging
# configuration is process-wide: it replaces (and closes) every handler on the
# root logger. A function that builds an application object has no business
# doing that — under pytest it would tear out the caplog handler and silently
# break unrelated tests. Every entrypoint (this file, a CLI, a worker's
# __main__) is responsible for configuring its own process.
configure_logging()

# uvicorn imports this name: `uvicorn app.main:app`
app = create_app()
