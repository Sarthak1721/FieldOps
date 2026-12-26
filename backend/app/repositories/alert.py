"""Alert data access."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.alert import Alert, AlertKey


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

    async def save(self, incident_id: int, alerts: Sequence[dict[str, Any]]) -> None:
        """Store what a message says about these alerts, new or known.

        ONE STATEMENT for all of them: fifty pods that crash together arrive in
        one message, and a query for each would be a hundred round trips while
        everybody else waits for the lock on the service.

        No two may have the same fingerprint. Postgres refuses to update a row
        twice in one statement.
        """
        statement = insert(Alert).values(
            [{"incident_id": incident_id, **alert} for alert in alerts]
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[Alert.incident_id, Alert.fingerprint],
                set_={
                    column: statement.excluded[column]
                    for column in (
                        "description",
                        "source_url",
                        "started_at",
                        "ended_at",
                    )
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
