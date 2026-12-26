"""Incident endpoints.

TWO WAYS IN, because there are two questions

    GET /services/{service_id}/incidents    what has happened to this one?
    GET /incidents                          what is broken right now?

An incident cannot exist without a service, so it is created underneath one:
the URL states the relationship. But somebody who has just been woken up does
not know which service to look at. That is what they came to find out, so
incidents can also be listed across all of them.

ACKNOWLEDGE AND RESOLVE ARE POSTS TO THEIR OWN URLS, not a PATCH of `status`.
They are things people do, each with its own rules and its own consequences,
and `{"status": "resolved"}` says nothing about what fixed it.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, status

from app.api.deps import (
    AnyAuthenticatedUser,
    IncidentServiceDep,
    PaginationDep,
)
from app.models.incident import IncidentSeverity
from app.schemas.incident import (
    IncidentCreate,
    IncidentPage,
    IncidentRead,
    IncidentResolve,
)

router = APIRouter(tags=["incidents"])

ServiceIdPath = Annotated[int, Path(ge=1, description="Service primary key.")]
IncidentIdPath = Annotated[int, Path(ge=1, description="Incident id.")]

StateFilter = Annotated[
    Literal["unresolved", "resolved"] | None,
    Query(
        description=(
            "'unresolved' covers open and acknowledged, which is what anyone "
            "on call actually wants to see. Leave it out for everything."
        )
    ),
]
SeverityFilter = Annotated[
    IncidentSeverity | None, Query(description="Filter by severity.")
]


def _resolved(state: str | None) -> bool | None:
    return None if state is None else state == "resolved"


@router.post(
    "/services/{service_id}/incidents",
    response_model=IncidentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Open an incident",
    responses={
        404: {"description": "No such service."},
        422: {"description": "The service is retired, or the start is in the future."},
    },
)
async def open_incident(
    service_id: ServiceIdPath,
    payload: IncidentCreate,
    incidents: IncidentServiceDep,
    current_user: AnyAuthenticatedUser,
) -> IncidentRead:
    """Report that something is wrong. A critical one marks the service down.

    ANYONE SIGNED IN MAY DO THIS, and pick up and resolve incidents too. The
    person who notices an outage is rarely the one with the right role, and a
    permission error is the last thing they need. Managing the list of
    services is a different job, and stays with leads.
    """
    incident = await incidents.open(service_id, payload, current_user)
    return IncidentRead.model_validate(incident)


@router.get(
    "/services/{service_id}/incidents",
    response_model=IncidentPage,
    status_code=status.HTTP_200_OK,
    summary="A service's incident history",
    responses={404: {"description": "No such service."}},
)
async def list_service_incidents(
    service_id: ServiceIdPath,
    incidents: IncidentServiceDep,
    pagination: PaginationDep,
    _user: AnyAuthenticatedUser,
    state: StateFilter = None,
    severity: SeverityFilter = None,
) -> IncidentPage:
    """Newest first."""
    items, total = await incidents.list(
        service_id=service_id,
        severity=severity,
        resolved=_resolved(state),
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return IncidentPage(
        items=[IncidentRead.model_validate(i) for i in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get(
    "/incidents",
    response_model=IncidentPage,
    status_code=status.HTTP_200_OK,
    summary="Incidents across all services",
)
async def list_incidents(
    incidents: IncidentServiceDep,
    pagination: PaginationDep,
    _user: AnyAuthenticatedUser,
    state: StateFilter = None,
    severity: SeverityFilter = None,
) -> IncidentPage:
    """Newest first. `?state=unresolved` is the on-call view.

    Each item embeds its service and the people involved, which is why the
    repository eagerly loads them. Without that, serialising 20 incidents
    would run up to 80 extra queries, or with lazy="raise", fail immediately.
    The error is the better failure.
    """
    items, total = await incidents.list(
        severity=severity,
        resolved=_resolved(state),
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return IncidentPage(
        items=[IncidentRead.model_validate(i) for i in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get(
    "/incidents/{incident_id}",
    response_model=IncidentRead,
    status_code=status.HTTP_200_OK,
    summary="Get one incident",
    responses={404: {"description": "No such incident."}},
)
async def get_incident(
    incident_id: IncidentIdPath,
    incidents: IncidentServiceDep,
    _user: AnyAuthenticatedUser,
) -> IncidentRead:
    """Flat URL: by this point the id alone identifies the resource."""
    incident = await incidents.get(incident_id)
    return IncidentRead.model_validate(incident)


@router.post(
    "/incidents/{incident_id}/acknowledge",
    response_model=IncidentRead,
    status_code=status.HTTP_200_OK,
    summary="Take an incident",
    responses={
        404: {"description": "No such incident."},
        409: {"description": "Somebody else is already on it."},
        422: {"description": "It has already been resolved."},
    },
)
async def acknowledge_incident(
    incident_id: IncidentIdPath,
    incidents: IncidentServiceDep,
    current_user: AnyAuthenticatedUser,
) -> IncidentRead:
    """Say "I am on it". Only one person can.

    Safe to repeat: pressing it again when it is already yours changes nothing
    and is not an error.
    """
    incident = await incidents.acknowledge(incident_id, current_user)
    return IncidentRead.model_validate(incident)


@router.post(
    "/incidents/{incident_id}/resolve",
    response_model=IncidentRead,
    status_code=status.HTTP_200_OK,
    summary="Resolve an incident",
    responses={
        404: {"description": "No such incident."},
        409: {"description": "Somebody else has already resolved it."},
    },
)
async def resolve_incident(
    incident_id: IncidentIdPath,
    payload: IncidentResolve,
    incidents: IncidentServiceDep,
    current_user: AnyAuthenticatedUser,
) -> IncidentRead:
    """Close it, saying what fixed it.

    Resolving the last critical incident marks the service healthy again. The
    response carries the service's new status, so a client can show it without
    asking again.
    """
    incident = await incidents.resolve(incident_id, current_user, payload.resolution)
    return IncidentRead.model_validate(incident)
