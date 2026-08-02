"""Service-info route.

Same shape as health.py: declare the contract, ask for dependencies,
build the response. No logic, no I/O.
"""

import platform
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.core.config import Settings, get_settings
from app.schemas.info import InfoResponse

router = APIRouter(tags=["meta"])


@router.get(
    "/info",
    response_model=InfoResponse,
    status_code=status.HTTP_200_OK,
    summary="Service metadata",
    description="Version, environment and runtime details. Useful for "
    "confirming which build is actually deployed.",
)
async def info(
    settings: Annotated[Settings, Depends(get_settings)],
) -> InfoResponse:
    """Report what this process is and how it is configured.

    `platform.python_version()` is chosen over `sys.version` because it
    returns a clean "3.11.9" string. `sys.version` returns a long banner
    including the compiler and build date — fine for a REPL, wrong for a
    machine-readable API field. Pick the API whose output shape matches
    your contract instead of post-processing a messier one.
    """
    return InfoResponse(
        service=settings.PROJECT_NAME,
        version=settings.APP_VERSION,
        environment=settings.ENVIRONMENT,
        python_version=platform.python_version(),
        # DERIVED from existing config, not a separate env var. One fact,
        # one source. A `DOCS_ENABLED` env var could contradict reality.
        docs_enabled=settings.docs_url is not None,
    )
