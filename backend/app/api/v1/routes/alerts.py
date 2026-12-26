"""Alerts: where a monitoring system reports, the key it needs for that, and
what it has reported about an incident."""

from typing import Annotated

from fastapi import APIRouter, Path, Response, status

from app.api.deps import (
    AlertSender,
    AlertServiceDep,
    AnyAuthenticatedUser,
    CurrentLead,
)
from app.schemas.alert import (
    AlertKeyCreated,
    AlertKeyRead,
    AlertMessage,
    AlertRead,
    AlertReceipt,
    GuideName,
    IncidentAlerts,
)

router = APIRouter(tags=["alerts"])

ServiceIdPath = Annotated[int, Path(ge=1, description="Service primary key.")]
IncidentIdPath = Annotated[int, Path(ge=1, description="Incident id.")]


@router.post(
    "/alerts",
    response_model=AlertReceipt,
    # 200 and not 201, because most messages create nothing. They repeat what
    # is known, and that has to be a success as well: Alertmanager sends
    # whatever it did not get rid of again.
    status_code=status.HTTP_200_OK,
    summary="Report an alert",
    responses={
        401: {"description": "The key is missing, wrong, or no longer valid."},
        422: {"description": "Not a message, or the service is retired."},
    },
)
async def receive_alerts(
    message: AlertMessage,
    alerts: AlertServiceDep,
    sender: AlertSender,
) -> AlertReceipt:
    """For monitoring systems. Takes what Prometheus Alertmanager sends.

    The key says which service it is about, so that is not in the body. An
    alert that is firing opens an incident, unless there already is one for the
    same problem.
    """
    return await alerts.receive(sender, message)


@router.get(
    "/incidents/{incident_id}/alerts",
    response_model=IncidentAlerts,
    status_code=status.HTTP_200_OK,
    summary="The alerts behind an incident",
    responses={404: {"description": "No such incident."}},
)
async def list_incident_alerts(
    incident_id: IncidentIdPath,
    alerts: AlertServiceDep,
    _user: AnyAuthenticatedUser,
) -> IncidentAlerts:
    """With the guides that have the same name as one of the alerts. Empty for
    an incident that a person opened."""
    found, total, guides = await alerts.for_incident(incident_id)
    return IncidentAlerts(
        alerts=[AlertRead.model_validate(alert) for alert in found],
        total=total,
        guides=[GuideName.model_validate(guide) for guide in guides],
    )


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
