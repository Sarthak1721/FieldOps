"""Alerts: the key that lets a monitoring system report on a service."""

from typing import Annotated

from fastapi import APIRouter, Path, Response, status

from app.api.deps import AlertServiceDep, AnyAuthenticatedUser, CurrentLead
from app.schemas.alert import AlertKeyCreated, AlertKeyRead

router = APIRouter(tags=["alerts"])

ServiceIdPath = Annotated[int, Path(ge=1, description="Service primary key.")]


@router.get(
    "/services/{service_id}/alert-key",
    response_model=AlertKeyRead | None,
    status_code=status.HTTP_200_OK,
    summary="Is a monitoring system connected?",
    responses={404: {"description": "No such service."}},
)
async def get_alert_key(
    service_id: ServiceIdPath,
    alerts: AlertServiceDep,
    _user: AnyAuthenticatedUser,
) -> AlertKeyRead | None:
    """When the key was created, by whom, and when it was last used.

    `null` and not a 404 if there is none. The service exists, and "nobody has
    connected anything" is an ordinary answer to this question.
    """
    key = await alerts.get_key(service_id)
    return None if key is None else AlertKeyRead.model_validate(key)


@router.post(
    "/services/{service_id}/alert-key",
    response_model=AlertKeyCreated,
    status_code=status.HTTP_201_CREATED,
    summary="Create a key for alerts",
    responses={
        403: {"description": "Requires lead or admin."},
        404: {"description": "No such service."},
        422: {"description": "The service is retired."},
    },
)
async def create_alert_key(
    service_id: ServiceIdPath,
    alerts: AlertServiceDep,
    current_user: CurrentLead,
) -> AlertKeyCreated:
    """Make a key and show it, this one time. An earlier one stops working."""
    key, secret = await alerts.create_key(service_id, current_user)
    return AlertKeyCreated(
        **AlertKeyRead.model_validate(key).model_dump(), key=secret
    )


@router.delete(
    "/services/{service_id}/alert-key",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Stop accepting alerts",
    responses={
        403: {"description": "Requires lead or admin."},
        404: {"description": "No such service."},
    },
)
async def delete_alert_key(
    service_id: ServiceIdPath,
    alerts: AlertServiceDep,
    _user: CurrentLead,
) -> Response:
    """The key stops working at once. Incidents it has opened stay."""
    await alerts.delete_key(service_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
