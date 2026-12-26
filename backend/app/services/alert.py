"""Alerts from monitoring systems, and the keys that let them in."""

import logging
import secrets

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.security import hash_key
from app.models.alert import AlertKey
from app.models.service import Service, ServiceStatus
from app.models.user import User
from app.repositories.alert import AlertRepository
from app.repositories.service import ServiceRepository

logger = logging.getLogger(__name__)

#: Says what it is, wherever it turns up: in a configuration file, in a log, or
#: in a commit where it should not be. The secret scan in CI looks for it.
KEY_PREFIX = "fieldops_"


class AlertService:
    """Business operations on alerts."""

    def __init__(
        self,
        repository: AlertRepository,
        service_repository: ServiceRepository,
        session: AsyncSession,
    ) -> None:
        self._repository = repository
        self._services = service_repository
        self._session = session

    # --- Keys ---------------------------------------------------------------

    async def get_key(self, service_id: int) -> AlertKey | None:
        """What there is to know about the key of a service, or None."""
        await self._service(service_id)
        return await self._repository.get_key(service_id)

    async def create_key(self, service_id: int, user: User) -> tuple[AlertKey, str]:
        """Make a new key for a service. The old one stops working.

        The key itself is in the return value AND NOWHERE ELSE. Not in the
        database, not in the log. This is the only time anybody sees it.
        """
        service = await self._service(service_id)
        if service.status is ServiceStatus.RETIRED:
            raise BusinessRuleError(
                f"'{service.slug}' is retired, so nothing can be wrong with it."
            )

        key = KEY_PREFIX + secrets.token_urlsafe(32)
        await self._repository.replace_key(
            service.id, key_hash=hash_key(key), created_by_id=user.id
        )
        await self._session.commit()
        logger.info(
            "New alert key for service=%s by user id=%s", service.slug, user.id
        )
        return await self._repository.get_key(service.id), key

    async def delete_key(self, service_id: int) -> None:
        """Stop accepting alerts for a service. Fine if it had no key."""
        service = await self._service(service_id)
        await self._repository.delete_key(service.id)
        await self._session.commit()
        logger.info("Alert key of service=%s removed", service.slug)

    # --- Helpers ------------------------------------------------------------

    async def _service(self, service_id: int) -> Service:
        service = await self._services.get_by_id(service_id)
        if service is None:
            raise NotFoundError("Service", service_id)
        return service
