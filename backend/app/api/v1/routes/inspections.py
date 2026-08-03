"""Inspection endpoints, nested under assets.

WHY NESTED URLS

    POST /assets/{asset_id}/inspections
    GET  /assets/{asset_id}/inspections

rather than a flat `/inspections?asset_id=14`. An inspection cannot exist
without an asset — it is a SUB-RESOURCE, not an independent thing that
happens to reference one. The URL says so, which means the relationship is
discoverable from the API surface alone.

A single inspection is still addressable flatly at `/inspections/{id}`, since
by then the id alone identifies it and forcing clients to remember the parent
would be pointless ceremony.
"""

from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from app.api.deps import (
    AnyAuthenticatedUser,
    InspectionServiceDep,
    PaginationDep,
)
from app.models.inspection import InspectionResult
from app.schemas.inspection import (
    InspectionCreate,
    InspectionPage,
    InspectionRead,
)

router = APIRouter(tags=["inspections"])

AssetIdPath = Annotated[int, Path(ge=1, description="Asset primary key.")]
InspectionIdPath = Annotated[int, Path(ge=1, description="Inspection id.")]


@router.post(
    "/assets/{asset_id}/inspections",
    response_model=InspectionRead,
    status_code=status.HTTP_201_CREATED,
    summary="Record an inspection",
    responses={
        404: {"description": "No such asset."},
        422: {"description": "The asset is decommissioned, or the date is future."},
    },
)
async def create_inspection(
    asset_id: AssetIdPath,
    payload: InspectionCreate,
    service: InspectionServiceDep,
    current_user: AnyAuthenticatedUser,
) -> InspectionRead:
    """Log an inspection against an asset.

    TECHNICIANS MAY DO THIS. It is the one write in the system they are
    trusted with, and correctly so: logging inspections is their job, while
    editing the asset register is not. Permissions should follow what people
    actually do, not a single "can write" flag.

    The inspector is taken from `current_user` — the access token — and never
    from the body. Letting a client name the inspector would let any
    technician file work under a colleague's name.
    """
    inspection = await service.create(asset_id, payload, current_user)
    return InspectionRead.model_validate(inspection)


@router.get(
    "/assets/{asset_id}/inspections",
    response_model=InspectionPage,
    status_code=status.HTTP_200_OK,
    summary="An asset's inspection history",
    responses={404: {"description": "No such asset."}},
)
async def list_inspections(
    asset_id: AssetIdPath,
    service: InspectionServiceDep,
    pagination: PaginationDep,
    _user: AnyAuthenticatedUser,
    result: Annotated[
        InspectionResult | None, Query(description="Filter by outcome.")
    ] = None,
) -> InspectionPage:
    """Newest first.

    Each item embeds its inspector, which is why the repository eagerly loads
    that relationship. Without it, serialising 20 inspections would touch
    `inspection.inspector` 20 times — 20 extra queries, or with lazy="raise",
    an immediate error. The error is the better failure.
    """
    items, total = await service.list_for_asset(
        asset_id,
        limit=pagination.limit,
        offset=pagination.offset,
        result_filter=result,
    )
    return InspectionPage(
        items=[InspectionRead.model_validate(i) for i in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get(
    "/inspections/{inspection_id}",
    response_model=InspectionRead,
    status_code=status.HTTP_200_OK,
    summary="Get one inspection",
    responses={404: {"description": "No such inspection."}},
)
async def get_inspection(
    inspection_id: InspectionIdPath,
    service: InspectionServiceDep,
    _user: AnyAuthenticatedUser,
) -> InspectionRead:
    """Flat URL: by this point the id alone identifies the resource."""
    inspection = await service.get(inspection_id)
    return InspectionRead.model_validate(inspection)
