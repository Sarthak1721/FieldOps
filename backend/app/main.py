"""Application entrypoint.

This module builds and exposes the ASGI application object. It wires
things together; it does not implement features.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown hook.

    Everything before `yield` runs once when the server boots.
    Everything after `yield` runs once when it shuts down.

    This is where connection pools, caches and background workers will be
    opened and closed in later phases. Doing it here — instead of at
    import time — means importing the module (as pytest does) has no
    side effects.
    """
    settings = get_settings()
    logger.info(
        "Starting %s in %s mode", settings.PROJECT_NAME, settings.ENVIRONMENT
    )
    yield
    logger.info("Shutting down %s", settings.PROJECT_NAME)


def create_app() -> FastAPI:
    """Application factory.

    Why a factory instead of a bare module-level `app = FastAPI()`?
      * A test can build a fresh, isolated app per test session.
      * Configuration is applied deliberately, in a known order.
      * The same pattern later lets us build an app with test settings.
    This is the standard pattern in Flask and Django too — learn it once.
    """
    configure_logging()          # do this FIRST so later steps can log
    settings = get_settings()

    app = FastAPI(
        title=settings.PROJECT_NAME,
        # Note: create_app() is NOT inside a request, so there is no
        # FastAPI dependency system available here. We call get_settings()
        # directly. Inside a route handler we use Depends() instead —
        # that is what makes handlers overridable in tests.
        version=settings.APP_VERSION,
        description="Industrial asset inspection & maintenance assistant.",
        docs_url=settings.docs_url,       # None in production
        redoc_url=None,                   # one docs UI is enough
        lifespan=lifespan,
    )

    # Every v1 endpoint lives under /api/v1. Versioning the URL means we
    # can ship a breaking /api/v2 later without stranding existing clients.
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    return app


# uvicorn imports this name: `uvicorn app.main:app`
app = create_app()
