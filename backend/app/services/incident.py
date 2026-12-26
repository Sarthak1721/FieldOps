"""Incident business logic: opening, picking up and resolving."""

import logging
from collections.abc import Sequence
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.models.incident import Incident, IncidentSeverity
from app.models.service import ServiceStatus
from app.models.user import User
from app.repositories.incident import IncidentRepository
from app.repositories.service import ServiceRepository
from app.schemas.incident import IncidentCreate

logger = logging.getLogger(__name__)


class IncidentService:
    """Business operations on incidents.

    AN INCIDENT AND ITS SERVICE CHANGE TOGETHER. A critical incident marks the
    service as down, and resolving the last critical one marks it healthy.
    Both writes are one transaction, and both start by LOCKING THE SERVICE ROW.

    The lock is there for this:

        a service is down with two critical incidents, A and B
        Asha resolves A.  "Is anything else critical?"  B is.  Stay down.
        Ravi resolves B.  "Is anything else critical?"  A is.  Stay down.

    Each transaction looks before the other has committed, so each sees the
    other's incident as still unresolved, and a service with no incidents at
    all stays "down" until somebody notices. Taking the row lock first makes
    the second one wait and then look again. Nothing about either transaction
    is wrong on its own, which is why this kind of bug survives code review.
    """

    def __init__(
        self,
        repository: IncidentRepository,
        service_repository: ServiceRepository,
        session: AsyncSession,
    ) -> None:
        self._repository = repository
        # This layer may depend on MORE THAN ONE repository. That is normal
        # and is exactly why it exists: coordinating several data sources
        # inside one transaction is business logic, and it has nowhere else to
        # live. A repository must never call another repository.
        self._services = service_repository
        self._session = session

    # --- Reads --------------------------------------------------------------

    async def get(self, incident_id: int) -> Incident:
        incident = await self._repository.get_by_id(incident_id)
        if incident is None:
            raise NotFoundError("Incident", incident_id)
        return incident

    async def list(
        self,
        *,
        limit: int,
        offset: int,
        service_id: int | None = None,
        severity: IncidentSeverity | None = None,
        resolved: bool | None = None,
    ) -> tuple[Sequence[Incident], int]:
        """Page through incidents, for one service or across all of them.

        The existence check is not redundant: without it, an unknown service
        id would return an empty page and a 200, telling the client "nothing
        has ever broken here" when the truth is "there is no such service".
        """
        if service_id is not None:
            service = await self._services.get_by_id(service_id)
            if service is None:
                raise NotFoundError("Service", service_id)

        filters = {
            "service_id": service_id,
            "severity": severity,
            "resolved": resolved,
        }
        items = await self._repository.list(limit=limit, offset=offset, **filters)
        total = await self._repository.count(**filters)
        return items, total

    # --- Opening ------------------------------------------------------------

    async def open(
        self, service_id: int, payload: IncidentCreate, opened_by: User
    ) -> Incident:
        """Report that something is wrong with a service.

        Note that the person comes from the ACCESS TOKEN, never from the
        payload. Identity is not something a client gets to assert.
        """
        service = await self._services.get_for_update(service_id)
        if service is None:
            raise NotFoundError("Service", service_id)

        # A DOMAIN RULE no database constraint could express: a service that
        # was switched off cannot break.
        if service.status is ServiceStatus.RETIRED:
            raise BusinessRuleError(
                f"'{service.slug}' is retired, so nothing can be wrong with it."
            )

        # A client may say when it started, so it has to be checked. A wrong
        # clock would otherwise open incidents tomorrow, and every "how long
        # were we down?" after that would come out negative.
        now = datetime.now(timezone.utc)
        opened_at = payload.opened_at or now
        if opened_at > now:
            raise BusinessRuleError("opened_at cannot be in the future.")

        incident = self._repository.add(
            Incident(
                service_id=service.id,
                title=payload.title,
                description=payload.description,
                severity=payload.severity,
                opened_at=opened_at,
                opened_by_id=opened_by.id,
            )
        )

        # Two writes, one transaction. "There is a critical incident" and "the
        # service is healthy" must never both be true, not even for the
        # moment between two commits.
        if (
            payload.severity is IncidentSeverity.CRITICAL
            and service.status is ServiceStatus.HEALTHY
        ):
            service.status = ServiceStatus.DOWN
            logger.info("Service %s is down: %s", service.slug, payload.title)

        await self._session.commit()
        logger.info(
            "Opened incident id=%s service=%s severity=%s by user id=%s",
            incident.id,
            service.slug,
            payload.severity.value,
            opened_by.id,
        )
        return await self.get(incident.id)

    # --- Picking up ---------------------------------------------------------

    async def acknowledge(self, incident_id: int, user: User) -> Incident:
        """Take an incident: "I am on it".

        NO LOCK HERE. Acknowledging changes nothing about the service, and the
        conditional UPDATE already guarantees a single winner.
        """
        taken = await self._repository.acknowledge(
            incident_id, user_id=user.id, at=datetime.now(timezone.utc)
        )
        await self._session.commit()

        incident = await self.get(incident_id)
        if taken:
            logger.info(
                "Incident id=%s acknowledged by user id=%s", incident_id, user.id
            )
            return incident

        if incident.is_resolved:
            raise BusinessRuleError("This incident has already been resolved.")

        if incident.acknowledged_by_id == user.id:
            # Not an error. Somebody pressed the button twice, or retried
            # after a timeout, and they do have it.
            return incident

        # The whole point of the button. Say WHO, so the next step is to talk
        # to them rather than to start fixing the same thing twice.
        raise ConflictError(f"{incident.acknowledged_by.full_name} is already on it.")

    # --- Resolving ----------------------------------------------------------

    async def resolve(self, incident_id: int, user: User, resolution: str) -> Incident:
        """Close an incident and, if it was the last critical one, the outage."""
        incident = await self.get(incident_id)

        # LOCK FIRST, then change, then look. See the class docstring for what
        # goes wrong in any other order.
        service = await self._services.get_for_update(incident.service_id)

        resolved = await self._repository.resolve(
            incident_id,
            user_id=user.id,
            at=datetime.now(timezone.utc),
            resolution=resolution,
        )
        if not resolved:
            await self._session.commit()   # nothing changed; lets go of the lock
            incident = await self.get(incident_id)
            raise ConflictError(
                f"{incident.resolved_by.full_name} has already resolved this."
            )

        # `service` can only be None if it was deleted, and deleting one with
        # unresolved incidents is refused.
        if (
            service is not None
            and service.status is ServiceStatus.DOWN
            and incident.severity is IncidentSeverity.CRITICAL
        ):
            still_critical = await self._repository.count(
                service_id=service.id,
                severity=IncidentSeverity.CRITICAL,
                resolved=False,
            )
            if still_critical == 0:
                service.status = ServiceStatus.HEALTHY
                logger.info("Service %s is healthy again", service.slug)

        await self._session.commit()
        logger.info("Incident id=%s resolved by user id=%s", incident_id, user.id)
        return await self.get(incident_id)
