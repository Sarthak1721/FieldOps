"""Asset CRUD endpoints.

Every handler in this file follows the same three-line shape:

    1. FastAPI validates the input against a schema,
    2. call exactly ONE service method,
    3. return the result; response_model serialises it.

No `if`, no query, no try/except. Errors raised by the service are turned
into status codes by app/api/errors.py. If a handler here grows a branch,
that branch is business logic and belongs in the service.
"""

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status

from app.api.deps import AssetServiceDep, PaginationDep
from app.models.asset import AssetStatus, AssetType
from app.schemas.asset import AssetCreate, AssetPage, AssetRead, AssetUpdate

router = APIRouter(prefix="/assets", tags=["assets"])

AssetIdPath = Annotated[int, Path(ge=1, description="Asset primary key.")]


@router.post(
    "",
    response_model=AssetRead,
    # 201 CREATED, not 200 OK. 201 specifically means "a new resource now
    # exists", and clients and caches treat the two differently. Using 200
    # for creation is the single most common status-code mistake in REST.
    status_code=status.HTTP_201_CREATED,
    summary="Create an asset",
    responses={409: {"description": "An asset with that tag already exists."}},
)
async def create_asset(
    payload: AssetCreate,
    service: AssetServiceDep,
) -> AssetRead:
    """Create a new asset.

    POST is NOT idempotent: calling it twice creates two resources — or here,
    the second call 409s on the unique tag. Compare with PUT and DELETE,
    which are idempotent by definition: repeating them leaves the system in
    the same state. That property is why a client may safely retry a failed
    DELETE but must be careful retrying a failed POST.
    """
    asset = await service.create(payload)
    return AssetRead.model_validate(asset)


@router.get(
    "",
    response_model=AssetPage,
    status_code=status.HTTP_200_OK,
    summary="List assets",
)
async def list_assets(
    service: AssetServiceDep,
    pagination: PaginationDep,
    status_filter: Annotated[
        AssetStatus | None,
        Query(alias="status", description="Filter by lifecycle status."),
    ] = None,
    asset_type: Annotated[
        AssetType | None, Query(description="Filter by equipment type.")
    ] = None,
    search: Annotated[
        str | None,
        Query(min_length=1, max_length=100, description="Match tag or name."),
    ] = None,
) -> AssetPage:
    """Return a page of assets.

    `alias="status"` lets the URL say `?status=operational` while the Python
    parameter is `status_filter` — necessary because `status` is already
    imported from fastapi in this module. Shadowing it would break the
    status.HTTP_* constants used above.
    """
    items, total = await service.list(
        limit=pagination.limit,
        offset=pagination.offset,
        status=status_filter,
        asset_type=asset_type,
        search=search,
    )
    return AssetPage(
        items=[AssetRead.model_validate(a) for a in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get(
    "/{asset_id}",
    response_model=AssetRead,
    status_code=status.HTTP_200_OK,
    summary="Get one asset",
    responses={404: {"description": "No asset with that id."}},
)
async def get_asset(asset_id: AssetIdPath, service: AssetServiceDep) -> AssetRead:
    """Fetch a single asset by id."""
    asset = await service.get(asset_id)
    return AssetRead.model_validate(asset)


@router.patch(
    "/{asset_id}",
    response_model=AssetRead,
    status_code=status.HTTP_200_OK,
    summary="Partially update an asset",
    responses={404: {"description": "No asset with that id."}},
)
async def update_asset(
    asset_id: AssetIdPath,
    payload: AssetUpdate,
    service: AssetServiceDep,
) -> AssetRead:
    """Update only the fields present in the request body.

    PATCH, not PUT. PUT means "replace the entire resource with this
    representation" — omit a field and it should be cleared. PATCH means
    "apply these changes". Using PUT with partial-update semantics is
    technically incorrect and confuses every client that reads the spec.
    """
    asset = await service.update(asset_id, payload)
    return AssetRead.model_validate(asset)


@router.delete(
    "/{asset_id}",
    # 204 NO CONTENT: succeeded, and there is deliberately no body. Returning
    # 200 with {"deleted": true} wastes bytes and invents a convention the
    # client must learn. status_code=204 also tells FastAPI not to expect a
    # return value.
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Delete an asset",
    responses={404: {"description": "No asset with that id."}},
)
async def delete_asset(asset_id: AssetIdPath, service: AssetServiceDep) -> Response:
    """Delete an asset permanently.

    DELETE is idempotent in the sense that the END STATE is the same however
    many times you call it. We still return 404 on the second call, because
    the client asked us to delete something that does not exist and deserves
    to know. Both behaviours are defensible; be consistent about which you
    chose.
    """
    await service.delete(asset_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
