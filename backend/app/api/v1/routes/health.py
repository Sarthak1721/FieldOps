"""Health-check routes.

A router is the OUTERMOST layer. Its only responsibilities are:
  * declare the URL, HTTP method and status code,
  * declare what goes in (request schema) and what comes out (response schema),
  * ask for its dependencies,
  * call ONE service function and return the result.

There must never be business logic or a database query in this file.
Health is the exception that proves the rule: it has no business logic
at all, which is exactly why it is the right first endpoint.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.core.config import Settings, get_settings
from app.schemas.health import HealthResponse

# An APIRouter is a mini-application. We build it here and the parent
# router mounts it later. This is what lets us add fifty endpoints
# without main.py ever growing.
router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthResponse,   # contract for the response body
    status_code=status.HTTP_200_OK,  # named constant, not the magic number 200
    summary="Liveness probe",
    description="Returns 200 while the process is running. Touches no I/O.",
)
async def health(
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    """Liveness check.

    `settings: Annotated[Settings, Depends(get_settings)]` is dependency
    injection. We are not calling get_settings() ourselves — we are
    declaring "I need a Settings" and letting FastAPI supply it. That
    single change is what makes this function testable: a test can swap
    the dependency for a fake without patching global state.
    """
    return HealthResponse(
        service=settings.PROJECT_NAME,
        environment=settings.ENVIRONMENT,
        version=settings.APP_VERSION,
    )
