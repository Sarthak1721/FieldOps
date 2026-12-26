"""What critical incidents do to the status of their service.

A critical incident marks its service as down, and the end of the last one marks
it healthy again. That is written here once, because an incident can begin and
end in two ways: a person says so, or an alert does.

WHOEVER CALLS THIS HAS TO HOLD THE LOCK ON THE SERVICE, taken with
ServiceRepository.get_for_update. See IncidentService for what goes wrong
without it. Nothing here commits: the status belongs to the same transaction as
the incident.
"""

import logging

from app.models.incident import IncidentSeverity
from app.models.service import Service, ServiceStatus
from app.repositories.incident import IncidentRepository

logger = logging.getLogger(__name__)


def begin(service: Service, why: str) -> None:
    """There is a critical incident now."""
    if service.status is ServiceStatus.HEALTHY:
        service.status = ServiceStatus.DOWN
        logger.info("Service %s is down: %s", service.slug, why)


async def end_if_over(service: Service, incidents: IncidentRepository) -> None:
    """One critical incident less. Was it the last?"""
    if service.status is not ServiceStatus.DOWN:
        return
    still_critical = await incidents.count(
        service_id=service.id, severity=IncidentSeverity.CRITICAL, resolved=False
    )
    if still_critical == 0:
        service.status = ServiceStatus.HEALTHY
        logger.info("Service %s is healthy again", service.slug)
