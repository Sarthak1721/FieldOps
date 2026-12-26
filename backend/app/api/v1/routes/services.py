"""Service CRUD endpoints.

Every handler in this file follows the same three-line shape:

    1. FastAPI validates the input against a schema,
    2. call the ServiceCatalog, where the business rules live,
    3. return the result; response_model serialises it.

No `if`, no query, no try/except. Errors raised by the catalog are turned into
status codes by app/api/errors.py. If a handler here grows a branch, that
branch is business logic and belongs in the catalog.
"""

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status

from app.api.deps import (
    AnyAuthenticatedUser,
    CurrentLead,
    PaginationDep,
    ServiceCatalogDep,
    SortDep,
)
from app.models.service import ServiceStatus, ServiceType
from app.schemas.service import (
    ServiceCreate,
    ServiceListItem,
    ServicePage,
    ServiceRead,
    ServiceStatusUpdate,
    ServiceUpdate,
)

router = APIRouter(prefix="/services", tags=["services"])

ServiceIdPath = Annotated[int, Path(ge=1, description="Service primary key.")]


@router.post(
    "",
    response_model=ServiceRead,
    # 201 CREATED, not 200 OK. 201 specifically means "a new resource now
    # exists", and clients and caches treat the two differently. Using 200
    # for creation is the single most common status-code mistake in REST.
    status_code=status.HTTP_201_CREATED,
    summary="Create a service",
    responses={409: {"description": "A service with that slug already exists."}},
)
async def create_service(
    payload: ServiceCreate,
    catalog: ServiceCatalogDep,
    _user: CurrentLead,
) -> ServiceRead:
    """Create a new service.

    POST is NOT idempotent: calling it twice creates two resources — or here,
    the second call 409s on the unique slug. Compare with PUT and DELETE,
    which are idempotent by definition: repeating them leaves the system in
    the same state. That property is why a client may safely retry a failed
    DELETE but must be careful retrying a failed POST.
    """
    service = await catalog.create(payload)
    return ServiceRead.model_validate(service)


@router.get(
    "",
    response_model=ServicePage,
    status_code=status.HTTP_200_OK,
    summary="List services",
)
async def list_services(
    catalog: ServiceCatalogDep,
    _user: AnyAuthenticatedUser,
    pagination: PaginationDep,
    sort: SortDep,
    status_filter: Annotated[
        ServiceStatus | None,
        Query(alias="status", description="Filter by status."),
    ] = None,
    service_type: Annotated[
        ServiceType | None, Query(description="Filter by type.")
    ] = None,
    search: Annotated[
        str | None,
        Query(min_length=1, max_length=100, description="Match slug or name."),
    ] = None,
) -> ServicePage:
    """Return a page of services.

    `alias="status"` lets the URL say `?status=healthy` while the Python
    parameter is `status_filter` — necessary because `status` is already
    imported from fastapi in this module. Shadowing it would break the
    status.HTTP_* constants used above.
    """
    items, total = await catalog.list(
        limit=pagination.limit,
        offset=pagination.offset,
        status=status_filter,
        service_type=service_type,
        search=search,
        sort_by=sort.sort_by,
        sort_order=sort.sort_order,
    )
    unresolved = await catalog.unresolved_incidents(items)
    return ServicePage(
        items=[
            ServiceListItem(
                **ServiceRead.model_validate(s).model_dump(),
                unresolved_incidents=unresolved[s.id],
            )
            for s in items
        ],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get(
    "/{service_id}",
    response_model=ServiceRead,
    status_code=status.HTTP_200_OK,
    summary="Get one service",
    responses={404: {"description": "No service with that id."}},
)
async def get_service(
    service_id: ServiceIdPath,
    catalog: ServiceCatalogDep,
    _user: AnyAuthenticatedUser,
) -> ServiceRead:
    """Fetch a single service by id."""
    service = await catalog.get(service_id)
    return ServiceRead.model_validate(service)


@router.patch(
    "/{service_id}",
    response_model=ServiceRead,
    status_code=status.HTTP_200_OK,
    summary="Partially update a service",
    responses={404: {"description": "No service with that id."}},
)
async def update_service(
    service_id: ServiceIdPath,
    payload: ServiceUpdate,
    catalog: ServiceCatalogDep,
    _user: CurrentLead,
) -> ServiceRead:
    """Update only the fields present in the request body.

    PATCH, not PUT. PUT means "replace the entire resource with this
    representation" — omit a field and it should be cleared. PATCH means
    "apply these changes". Using PUT with partial-update semantics is
    technically incorrect and confuses every client that reads the spec.
    """
    service = await catalog.update(service_id, payload)
    return ServiceRead.model_validate(service)


@router.patch(
    "/{service_id}/status",
    response_model=ServiceRead,
    status_code=status.HTTP_200_OK,
    summary="Change a service's status by hand",
    responses={
        404: {"description": "No service with that id."},
        422: {"description": "Not allowed from here, or incidents are open."},
    },
)
async def change_service_status(
    service_id: ServiceIdPath,
    payload: ServiceStatusUpdate,
    catalog: ServiceCatalogDep,
    _user: CurrentLead,
) -> ServiceRead:
    """Move a service between healthy, down and retired.

    Critical incidents already do most of this on their own. What is left for
    a person is retiring a service, and correcting a status that is wrong.

    A SUB-RESOURCE endpoint rather than a field in the generic PATCH, because
    changing status is a state TRANSITION with rules. Folding it into the
    generic update would force every one of them to be re-evaluated on a
    request that might only be fixing a typo in `notes`.

    Separate endpoints also make permissions expressible: "who may retire a
    service?" is a different question from "who may correct its team?"
    """
    service = await catalog.change_status(service_id, payload.status, payload.reason)
    return ServiceRead.model_validate(service)


@router.post(
    "/{service_id}/restore",
    response_model=ServiceRead,
    status_code=status.HTTP_200_OK,
    summary="Restore a soft-deleted service",
    responses={
        404: {"description": "No service with that id."},
        409: {"description": "The slug has been reused by another service."},
    },
)
async def restore_service(
    service_id: ServiceIdPath,
    catalog: ServiceCatalogDep,
    _user: CurrentLead,
) -> ServiceRead:
    """Undo a soft delete.

    POST, not PUT: this is an ACTION on a resource, not the replacement of a
    representation. The `/restore` sub-path names the verb explicitly, which
    is the accepted REST convention for operations that are not plain CRUD.

    Idempotent in effect — restoring an already-live service returns it
    unchanged rather than erroring, so a client can safely retry.
    """
    service = await catalog.restore(service_id)
    return ServiceRead.model_validate(service)


@router.delete(
    "/{service_id}",
    # 204 NO CONTENT: succeeded, and there is deliberately no body. Returning
    # 200 with {"deleted": true} wastes bytes and invents a convention the
    # client must learn. status_code=204 also tells FastAPI not to expect a
    # return value.
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Delete a service",
    responses={404: {"description": "No service with that id."}},
)
async def delete_service(
    service_id: ServiceIdPath,
    catalog: ServiceCatalogDep,
    _user: CurrentLead,
) -> Response:
    """SOFT delete: the service disappears from the API but the row survives.

    Recoverable via POST /services/{id}/restore.

    DELETE is idempotent in the sense that the END STATE is the same however
    many times you call it. We still return 404 on the second call, because
    the service is no longer visible and the client asked us to delete
    something that (as far as the API is concerned) does not exist. Both
    behaviours are defensible; be consistent about which you chose.
    """
    await catalog.delete(service_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
