"""Application factory and lifespan management.

WHY THIS IS A SEPARATE MODULE FROM main.py
------------------------------------------
uvicorn is started as `uvicorn app.main:app`, which means `app.main` must
expose a module-level `app` object. Building that object calls get_settings(),
which reads .env — so merely IMPORTING app.main constructs an application and
touches the filesystem.

That is fatal for tests. pytest imports conftest.py before running any fixture,
so `from app.main import create_app` would build an app using the developer's
personal .env before our hermetic-environment fixture ever gets a chance to run.
We hit exactly that: a stray value in .env crashed test COLLECTION, with a
traceback pointing at pydantic rather than at the real cause.

Splitting the two roles fixes it cleanly:

    app/factory.py   defines create_app()   -> importing it does NOTHING
    app/main.py      calls  create_app()    -> importing it builds the app

Tests import the factory. uvicorn imports the entrypoint. Nobody pays for a
side effect they did not ask for.

This is the general principle: A MODULE THAT DEFINES THINGS AND A MODULE THAT
DOES THINGS SHOULD NOT BE THE SAME MODULE.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.errors import register_exception_handlers
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.db.session import dispose_engine

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown hook.

    Everything before `yield` runs once when the server boots.
    Everything after `yield` runs once when it shuts down.

    This is where connection pools, caches and background workers are opened
    and closed. Doing it here — rather than at import time — is what keeps
    importing this module free of side effects.
    """
    settings = get_settings()
    logger.info(
        "Starting %s in %s mode", settings.PROJECT_NAME, settings.ENVIRONMENT
    )
    # Log the SAFE uri — the one with the password masked.
    logger.info("Database target: %s", settings.safe_database_uri)

    # NO CLEANING UP OF HALF-FINISHED GUIDES HERE. Only the worker knows
    # whether one is being processed right now, so only the worker may decide
    # that it was abandoned. Restarting the API does not interrupt anything.

    yield

    # Shutdown: return every pooled connection to Postgres before the process
    # exits. Skipping this leaves connections open until the server times them
    # out, which during a rolling deploy means the old and new versions of the
    # app compete for the connection limit.
    await dispose_engine()
    logger.info("Shutting down %s", settings.PROJECT_NAME)


def create_app() -> FastAPI:
    """Build a fully configured FastAPI application.

    Why a factory instead of a bare module-level `app = FastAPI()`?
      * A test can build a fresh, isolated app per test.
      * Configuration is applied deliberately, in a known order.
      * The same function can build an app with test settings.
    Flask and Django use the identical pattern. Learn it once.
    """
    # NOTE: configure_logging() is deliberately NOT called here.
    #
    # It reconfigures the process-wide root logger, and `force=True` inside it
    # closes any handler already attached. Building an application object must
    # not have process-wide side effects — a test that constructs an app would
    # otherwise destroy pytest's caplog handler for the whole session, and
    # unrelated tests would fail depending on filename ordering. That happened.
    #
    # Entrypoints configure logging. app/main.py does it before calling us.
    settings = get_settings()

    app = FastAPI(
        title=settings.PROJECT_NAME,
        version=settings.APP_VERSION,
        description="Incidents, and guides that answer with their sources.",
        docs_url=settings.docs_url,       # None in production
        redoc_url=None,                   # one docs UI is enough
        lifespan=lifespan,
    )

    # CORS must be added BEFORE the routers.
    #
    # Middleware wraps the app from the outside in, and the preflight OPTIONS
    # request has to be intercepted before routing. Without this middleware
    # nothing handles OPTIONS at all, so FastAPI's router rejects it with 405
    # — the route only allows POST — and the browser blocks the real request
    # having never sent it. The console then reports a missing
    # Access-Control-Allow-Origin header, which is true but describes the
    # symptom rather than the cause.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        # We send Authorization headers, not cookies, so this is not strictly
        # required today. It is set because it will be the moment anything
        # uses a cookie, and because it is the flag that makes allow_origins
        # legally unable to be "*" — a guard rail worth having on.
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
        # How long a browser may cache the preflight. Without it every
        # non-simple request costs TWO round trips instead of one.
        max_age=600,
    )

    # Translate domain exceptions into HTTP responses. Registered BEFORE the
    # routers purely for readability — Starlette resolves handlers at request
    # time, so the order relative to routes does not actually matter.
    register_exception_handlers(app)

    # Every v1 endpoint lives under /api/v1. Versioning the URL means we can
    # ship a breaking /api/v2 later without stranding existing clients.
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    return app
