"""Alert data access."""

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any, NamedTuple

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.alert import Alert, AlertKey


class Times(NamedTuple):
    """When an alert began and when it ended, as far as an incident knows it."""

    started_at: datetime
    ended_at: datetime | None


class AlertRepository:
    """Query and persist alerts, and the keys they come with. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- Keys ---------------------------------------------------------------

    async def get_key(self, service_id: int) -> AlertKey | None:
        """The key of a service, with whoever created it.

        `populate_existing` because replace_key writes past the objects that
        this session already knows.
        """
        result = await self._session.execute(
            select(AlertKey)
            .where(AlertKey.service_id == service_id)
            .options(selectinload(AlertKey.created_by))
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def find_key(self, key_hash: str) -> AlertKey | None:
        """Whose key is this? Also finds the one of a deleted service, because
        deleting a service is soft and leaves its key where it is."""
        result = await self._session.execute(
            select(AlertKey).where(AlertKey.key_hash == key_hash)
        )
        return result.scalar_one_or_none()

    async def replace_key(
        self, service_id: int, *, key_hash: str, created_by_id: int
    ) -> None:
        """Give a service a key. If it had one, that one stops working.

        ONE STATEMENT for both cases. Asking first whether there is a key would
        leave a moment in which somebody else creates one, and then the INSERT
        fails.
        """
        fresh = {
            "key_hash": key_hash,
            "created_by_id": created_by_id,
            "created_at": func.now(),
            "last_used_at": None,
        }
        await self._session.execute(
            insert(AlertKey)
            .values(service_id=service_id, **fresh)
            .on_conflict_do_update(index_elements=[AlertKey.service_id], set_=fresh)
        )

    async def delete_key(self, service_id: int) -> None:
        await self._session.execute(
            delete(AlertKey).where(AlertKey.service_id == service_id)
        )

    # --- Alerts -------------------------------------------------------------

    async def list_for_incident(
        self, incident_id: int, *, limit: int
    ) -> Sequence[Alert]:
        """What is still firing first, and of those what began first."""
        result = await self._session.execute(
            select(Alert)
            .where(Alert.incident_id == incident_id)
            .order_by(Alert.ended_at.desc().nulls_first(), Alert.started_at, Alert.id)
            .limit(limit)
        )
        return result.scalars().all()

    async def count_for_incident(self, incident_id: int) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(Alert)
            .where(Alert.incident_id == incident_id)
        )
        return result.scalar_one()

    async def times(
        self, incident_id: int, fingerprints: Collection[str]
    ) -> dict[str, Times]:
        """What is known about these alerts of an incident, by their fingerprint."""
        rows = await self._session.execute(
            select(Alert.fingerprint, Alert.started_at, Alert.ended_at).where(
                Alert.incident_id == incident_id, Alert.fingerprint.in_(fingerprints)
            )
        )
        return {fingerprint: Times(*times) for fingerprint, *times in rows}

    async def save(self, incident_id: int, alerts: Sequence[dict[str, Any]]) -> None:
        """Store what a message says about these alerts, new or known.

        ONE STATEMENT for all of them: fifty pods that crash together arrive in
        one message, and a query for each would be a hundred round trips while
        everybody else waits for the lock on the service.

        No two may have the same fingerprint. Postgres refuses to update a row
        twice in one statement.
        """
        if not alerts:
            return   # there is no INSERT without rows
        statement = insert(Alert).values(
            [{"incident_id": incident_id, **alert} for alert in alerts]
        )
        new = statement.excluded
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[Alert.incident_id, Alert.fingerprint],
                set_={
                    # What a message leaves out has not become untrue. "It is over"
                    # often comes without saying again what it was.
                    "description": func.coalesce(new.description, Alert.description),
                    "source_url": func.coalesce(new.source_url, Alert.source_url),
                    "started_at": new.started_at,
                    "ended_at": new.ended_at,
                },
            )
        )

    async def end_all(self, incident_id: int, *, at: datetime) -> None:
        """Whatever was still firing has stopped."""
        await self._session.execute(
            update(Alert)
            .where(Alert.incident_id == incident_id, Alert.ended_at.is_(None))
            .values(ended_at=at)
        )

    async def stopped_at(self, incident_id: int) -> datetime | None:
        """When the last alert of an incident stopped. None if one has not."""
        still_firing, last = (
            await self._session.execute(
                select(
                    func.bool_or(Alert.ended_at.is_(None)), func.max(Alert.ended_at)
                ).where(Alert.incident_id == incident_id)
            )
        ).one()
        return None if still_firing else last
