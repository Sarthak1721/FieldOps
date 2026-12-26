"""Alert data access."""

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.alert import AlertKey


class AlertRepository:
    """Query and persist the keys of monitoring systems. Never commits."""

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
