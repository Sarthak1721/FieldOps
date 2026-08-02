"""Health-check routes.

A router is the OUTERMOST layer. Its only responsibilities are:
  * declare the URL, HTTP method and status code,
  * declare what goes in (request schema) and what comes out (response schema),
  * ask for its dependencies,
  * call ONE service function and return the result.

There must never be business logic or a database query in this file.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.core.config import Settings, get_settings
from app.db.session import check_database_connection
from app.schemas.health import (
    DependencyStatus,
    HealthResponse,
    ReadinessResponse,
)

# An APIRouter is a mini-application. We build it here and the parent
# router mounts it later. This is what lets us add fifty endpoints
# without main.py ever growing.
router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Liveness probe",
    description="Returns 200 while the process is running. Touches no I/O.",
)
async def health(
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    """LIVENESS: is this process alive?

    Deliberately checks NOTHING external. A liveness probe that queries the
    database is a bug: when Postgres has a 30-second blip, every API
    instance reports unhealthy, Kubernetes kills them all, and a recoverable
    database hiccup becomes a total outage. Liveness answers exactly one
    question — "is this process wedged and in need of a restart?"
    """
    return HealthResponse(
        service=settings.PROJECT_NAME,
        environment=settings.ENVIRONMENT,
        version=settings.APP_VERSION,
    )


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    summary="Readiness probe",
    description=(
        "Returns 200 when every dependency is reachable, 503 otherwise. "
        "Load balancers use this to decide whether to route traffic here."
    ),
    responses={
        200: {"description": "All dependencies healthy."},
        503: {"description": "At least one dependency is unreachable."},
    },
)
async def readiness(
    response: Response,
    db_healthy: Annotated[bool, Depends(check_database_connection)],
) -> ReadinessResponse:
    """READINESS: can this process actually serve a useful request?

    Liveness vs readiness, the distinction interviewers probe:

      LIVENESS  fails -> RESTART me. The process is broken.
      READINESS fails -> STOP SENDING me traffic, but leave me running.
                         I am fine; something I depend on is not.

    Conflating them is how a brief database outage turns into a
    crash-loop across your entire fleet.

    Injecting the check with Depends(check_database_connection) rather
    than calling it directly is what lets a test force either outcome
    without a real database.
    """
    dependencies = [DependencyStatus(name="postgresql", healthy=db_healthy)]
    ready = all(dep.healthy for dep in dependencies)

    if not ready:
        # 503 SERVICE UNAVAILABLE — the correct code for "I am up but
        # temporarily cannot serve." Not 500 (that means WE crashed) and
        # definitely not 200 with {"ready": false}, which every load
        # balancer on earth would happily read as healthy. The STATUS CODE
        # is the machine-readable part; the body is for humans.
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(ready=ready, dependencies=dependencies)
