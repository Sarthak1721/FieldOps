"""Incident data access — and the home of the N+1 lesson.

Every read method here decides EXPLICITLY what related data to load. That is
forced on us by `lazy="raise"` on the model, and it is the point: the loading
strategy is a query decision, made where the query is built, visible in code
review.
"""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.incident import Incident, IncidentSeverity, IncidentStatus


class IncidentRepository:
    """Query and persist Incident rows. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- Reads --------------------------------------------------------------

    async def get_by_id(self, incident_id: int) -> Incident | None:
        """Fetch one incident WITH its service and people loaded.

        `populate_existing` matters after a change. The status is changed by an
        UPDATE statement, which the objects already in this session know
        nothing about. Without it, reading back the incident you have just
        resolved returns the unresolved one still held in memory.
        """
        result = await self._session.execute(
            self._with_related(select(Incident))
            .where(Incident.id == incident_id)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def get_unresolved_by_alert(
        self, service_id: int, alert_group: str
    ) -> Incident | None:
        """The incident that these alerts are about, if it is not over yet.

        At most one: uq_incidents_unresolved_alert_group makes sure of it.
        """
        result = await self._session.execute(
            select(Incident)
            .where(
                Incident.service_id == service_id,
                Incident.alert_group == alert_group,
                Incident.status != IncidentStatus.RESOLVED,
            )
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def list(
        self,
        *,
        limit: int,
        offset: int,
        service_id: int | None = None,
        severity: IncidentSeverity | None = None,
        resolved: bool | None = None,
    ) -> Sequence[Incident]:
        """One page of incidents, newest first."""
        stmt = self._apply_filters(
            self._with_related(select(Incident)),
            service_id=service_id,
            severity=severity,
            resolved=resolved,
        )
        # `id` breaks ties: two incidents can share an opened_at, and tied rows
        # have no guaranteed order, which would make pages overlap.
        stmt = stmt.order_by(Incident.opened_at.desc(), Incident.id.desc())

        rows = await self._session.execute(stmt.limit(limit).offset(offset))
        return rows.scalars().all()

    async def count(
        self,
        *,
        service_id: int | None = None,
        severity: IncidentSeverity | None = None,
        resolved: bool | None = None,
    ) -> int:
        """Count rows matching the same filters, ignoring paging."""
        stmt = self._apply_filters(
            select(func.count()).select_from(Incident),
            service_id=service_id,
            severity=severity,
            resolved=resolved,
        )
        rows = await self._session.execute(stmt)
        return rows.scalar_one()

    async def unresolved_counts(self, service_ids: Sequence[int]) -> dict[int, int]:
        """How many unresolved incidents each of MANY services has, in ONE query.

        THE N+1 FIX, and the reason this method exists at all.

        The naive way to render a list of 50 services with "2 open incidents"
        next to each is to loop and ask per service:

            for service in services:                  # 1 query for the services
                n = await repo.count(service.id)      # + 1 query EACH
                                                      # = 51 queries

        That is the N+1 problem. It is invisible in development with three
        rows and lethal in production with fifty — every query is a network
        round trip, so 51 sequential round trips at 2ms each is over 100ms of
        pure waiting. One GROUP BY replaces all of them.

        Returns a dict so the caller can look up in O(1) rather than searching
        a list per service — an N+1 in memory instead of in SQL is still an
        N+1. Services with none are present as 0, so nobody has to handle two
        shapes of missing.
        """
        if not service_ids:
            return {}

        rows = await self._session.execute(
            select(Incident.service_id, func.count())
            .where(Incident.service_id.in_(service_ids))
            .where(Incident.status != IncidentStatus.RESOLVED)
            .group_by(Incident.service_id)
        )
        counts = {service_id: total for service_id, total in rows.all()}
        return {service_id: counts.get(service_id, 0) for service_id in service_ids}

    # --- Changing status ----------------------------------------------------

    async def acknowledge(
        self, incident_id: int, *, user_id: int, at: datetime
    ) -> bool:
        """Give an OPEN incident to somebody. False if it was not open.

        ONE CONDITIONAL UPDATE, not a read followed by a write. At 3 a.m. two
        people press the button in the same second. Read-then-write lets both
        see "open" and both save, and the second silently takes the incident
        from the first, who is already logged in to the server. Here the
        database lets exactly one of them through.
        """
        result = await self._session.execute(
            update(Incident)
            .where(Incident.id == incident_id, Incident.status == IncidentStatus.OPEN)
            .values(
                status=IncidentStatus.ACKNOWLEDGED,
                acknowledged_by_id=user_id,
                acknowledged_at=at,
            )
            .execution_options(synchronize_session=False)
        )
        return bool(result.rowcount)

    async def resolve(
        self, incident_id: int, *, user_id: int, at: datetime, resolution: str
    ) -> bool:
        """Close an incident. False if it was already resolved.

        Conditional for the same reason: the second person to resolve it must
        not overwrite what the first one wrote about how it was fixed.
        """
        result = await self._session.execute(
            update(Incident)
            .where(
                Incident.id == incident_id,
                Incident.status != IncidentStatus.RESOLVED,
            )
            .values(
                status=IncidentStatus.RESOLVED,
                resolved_by_id=user_id,
                resolved_at=at,
                resolution=resolution,
            )
            .execution_options(synchronize_session=False)
        )
        return bool(result.rowcount)

    async def close_unless_taken(
        self, incident_id: int, *, at: datetime, resolution: str
    ) -> bool:
        """End an incident that nobody has picked up. False if somebody has.

        CONDITIONAL LIKE THE TWO ABOVE, and here it settles who comes first.
        The alert stops in the same second in which somebody presses
        "Acknowledge". Either they get it and it stays open for them, or it is
        over and they are told so. It is never closed under their hands.
        """
        result = await self._session.execute(
            update(Incident)
            .where(Incident.id == incident_id, Incident.status == IncidentStatus.OPEN)
            .values(
                status=IncidentStatus.RESOLVED, resolved_at=at, resolution=resolution
            )
            .execution_options(synchronize_session=False)
        )
        return bool(result.rowcount)

    # --- Writes -------------------------------------------------------------

    def add(self, incident: Incident) -> Incident:
        self._session.add(incident)
        return incident

    async def flush(self) -> None:
        """Send what is staged, so that a new incident has its id. No commit."""
        await self._session.flush()

    # --- Query construction -------------------------------------------------

    @staticmethod
    def _with_related(stmt: Select) -> Select:
        """Everything the API shows with an incident, so no read forgets it.

        WHY selectinload AND NOT joinedload — the two eager-loading
        strategies, and the difference matters for pagination:

          joinedload   emits ONE query with a LEFT JOIN. Efficient for
                       many-to-one, but on a one-to-many it multiplies rows,
                       and LIMIT then applies to the JOINED row count rather
                       than to the parent — so "10 incidents" can silently
                       return 4. This is a genuinely common bug.

          selectinload emits a second query: `WHERE id IN (...)`. LIMIT applies
                       to the parent query, so pagination is correct.

        These relationships are all many-to-one, so joinedload would be safe
        here. Using selectinload uniformly means nobody has to re-derive that
        analysis per relationship.
        """
        return stmt.options(
            selectinload(Incident.service),
            selectinload(Incident.opened_by),
            selectinload(Incident.acknowledged_by),
            selectinload(Incident.resolved_by),
        )

    @staticmethod
    def _apply_filters(
        stmt: Select,
        *,
        service_id: int | None,
        severity: IncidentSeverity | None,
        resolved: bool | None,
    ) -> Select:
        """Shared WHERE clauses, so list() and count() cannot drift apart."""
        if service_id is not None:
            stmt = stmt.where(Incident.service_id == service_id)
        if severity is not None:
            stmt = stmt.where(Incident.severity == severity)
        if resolved is True:
            stmt = stmt.where(Incident.status == IncidentStatus.RESOLVED)
        elif resolved is False:
            # Written exactly like the condition on ix_incidents_unresolved.
            # Postgres only uses a partial index when it can prove that the
            # query stays inside it.
            stmt = stmt.where(Incident.status != IncidentStatus.RESOLVED)
        return stmt
