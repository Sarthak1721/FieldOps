"""Business rules for services, the things FieldOps looks after.

Called ServiceCatalog rather than ServiceService: "service" is both the name
of the entity and the usual name of this layer. See app/models/service.py.

Rules for this layer:
  * it knows about the domain and the repository,
  * it knows NOTHING about HTTP. No FastAPI import appears in this file, and
    that is the test of whether the architecture is real,
  * it OWNS the transaction. Only this layer knows when a business operation
    is complete, so only this layer commits.

You could import this module in a CLI script, a background worker or a test with
no web server installed, and it would work unchanged. That is the point.
"""

import logging
from collections.abc import Sequence

# NOTE `datetime.UTC` is a Python 3.11+ alias. This project targets 3.10,
# where only `timezone.utc` exists — the same object, older spelling.
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.models.incident import IncidentSeverity
from app.models.service import (
    ALLOWED_STATUS_TRANSITIONS,
    Service,
    ServiceStatus,
    ServiceType,
)
from app.repositories.incident import IncidentRepository
from app.repositories.service import ServiceRepository
from app.schemas.service import ServiceCreate, ServiceUpdate
from app.schemas.sorting import ServiceSortField, SortOrder

logger = logging.getLogger(__name__)


class ServiceCatalog:
    """Business operations on services."""

    def __init__(
        self,
        repository: ServiceRepository,
        incident_repository: IncidentRepository,
        session: AsyncSession,
    ) -> None:
        self._repository = repository
        self._incidents = incident_repository
        # The session is here ONLY to control the transaction
        # (commit / rollback). It must never build queries with it — that is
        # the repository's job, and reaching around the repository here is
        # how layering quietly dies.
        self._session = session

    # --- Reads --------------------------------------------------------------

    async def get(self, service_id: int) -> Service:
        """Fetch a service, or raise.

        Note the difference from the repository: the repo returns None for
        "no row", which is a neutral fact about data. THIS layer decides that
        absence is an error worth raising. Data access reports; business logic
        judges.
        """
        service = await self._repository.get_by_id(service_id)
        if service is None:
            raise NotFoundError("Service", service_id)
        return service

    async def list(
        self,
        *,
        limit: int,
        offset: int,
        status: ServiceStatus | None = None,
        service_type: ServiceType | None = None,
        search: str | None = None,
        sort_by: ServiceSortField = ServiceSortField.CREATED_AT,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[Sequence[Service], int]:
        """Return one page of services and the total matching count."""
        items = await self._repository.list(
            limit=limit,
            offset=offset,
            status=status,
            service_type=service_type,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
        )
        total = await self._repository.count(
            status=status, service_type=service_type, search=search
        )
        return items, total

    async def unresolved_incidents(
        self, services: Sequence[Service]
    ) -> dict[int, int]:
        """How many incidents each of these services still has. One query."""
        return await self._incidents.unresolved_counts([s.id for s in services])

    # --- Writes -------------------------------------------------------------

    async def create(self, payload: ServiceCreate) -> Service:
        """Create a service, enforcing slug uniqueness.

        NOTE THE DOUBLE CHECK, and why it is not redundant:

        The pre-check (`get_by_slug`) exists to produce a clear 409 with the
        offending field named. But between that SELECT and our INSERT another
        request can insert the same slug — a classic TOCTOU (time-of-check to
        time-of-use) race. So we ALSO catch IntegrityError from the database's
        UNIQUE constraint.

        The database constraint is the real guarantee; the pre-check is only
        for a better error message. If you keep just one, keep the constraint.
        Application-level uniqueness checks without a UNIQUE index are one of
        the most common data-integrity bugs in production systems.
        """
        existing = await self._repository.get_by_slug(payload.slug)
        if existing is not None:
            raise ConflictError(
                f"A service called '{payload.slug}' already exists.", field="slug"
            )

        service = Service(**payload.model_dump())
        self._repository.add(service)

        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            logger.warning("Race lost on slug uniqueness for %s", payload.slug)
            raise ConflictError(
                f"A service called '{payload.slug}' already exists.", field="slug"
            ) from exc

        # After commit the object is still usable because we set
        # expire_on_commit=False on the sessionmaker in Phase 2A. Without
        # that, reading service.id here would fire a fresh SELECT — and under
        # asyncio it would raise MissingGreenlet instead.
        await self._session.refresh(service)
        logger.info("Created service id=%s slug=%s", service.id, service.slug)
        return service

    async def update(self, service_id: int, payload: ServiceUpdate) -> Service:
        """Apply a PARTIAL update.

        `exclude_unset=True` is the whole trick. It returns only the keys the
        client ACTUALLY SENT, which is what makes PATCH semantics work:

            {"name": "New"}   -> {"name": "New"}
            {"url": null}     -> {"url": None}     clear it
            {}                -> {}                no change

        Without it, every unsent field would come back as its default (None)
        and a PATCH of one field would wipe every other field on the row.
        That bug is silent, common, and destroys data.
        """
        service = await self.get(service_id)

        changes = payload.model_dump(exclude_unset=True)
        if not changes:
            # Nothing to do. Returning early avoids bumping updated_at for a
            # request that changed nothing, which would corrupt audit trails.
            return service

        for field, value in changes.items():
            setattr(service, field, value)

        await self._session.commit()
        await self._session.refresh(service)
        logger.info("Updated service id=%s fields=%s", service.id, sorted(changes))
        return service

    async def change_status(
        self, service_id: int, new_status: ServiceStatus, reason: str | None = None
    ) -> Service:
        """Move a service to a new status by hand, enforcing the rules.

        Usually nobody has to: critical incidents mark a service as down and
        resolving them marks it healthy (see IncidentService). This is for
        retiring a service, and for putting the status right when the world
        and the incident list disagree.

        A constraint that exists purely because the domain says so is not a
        type error, not a uniqueness violation, and no database constraint can
        express it. It lives here because this is where domain rules live.

        Note it raises BusinessRuleError, which maps to 422: the request is
        syntactically perfect and every field is valid; the operation is
        simply not allowed from the current state.
        """
        service = await self._get_locked(service_id)

        # A no-op transition is not an error. Idempotence: a client retrying
        # after a timeout should succeed, not get a confusing 422 about a
        # change that already happened.
        if service.status == new_status:
            return service

        allowed = ALLOWED_STATUS_TRANSITIONS[service.status]
        if new_status not in allowed:
            permitted = (
                ", ".join(sorted(s.value for s in allowed)) or "nothing (terminal)"
            )
            raise BusinessRuleError(
                f"Cannot change status from '{service.status.value}' to "
                f"'{new_status.value}'. Allowed from "
                f"'{service.status.value}': {permitted}."
            )

        if new_status is ServiceStatus.RETIRED:
            await self._refuse_if_unresolved(service, "retired")
        if new_status is ServiceStatus.HEALTHY:
            # Otherwise the status page is green while the site is down, and
            # the green page is the one people believe.
            await self._refuse_if_unresolved(
                service, "marked healthy", severity=IncidentSeverity.CRITICAL
            )

        previous = service.status
        service.status = new_status
        await self._session.commit()
        await self._session.refresh(service)

        # Logged at INFO with both states. Status changes are exactly what an
        # incident review reconstructs afterwards, and "it changed" is useless
        # without "from what, to what, and why".
        logger.info(
            "Service id=%s status %s -> %s (reason=%s)",
            service.id,
            previous.value,
            new_status.value,
            reason or "not given",
        )
        return service

    async def delete(self, service_id: int) -> None:
        """SOFT delete: mark the service as deleted without destroying the row.

        Why soft rather than hard:
          * accidental deletion becomes a five-minute restore instead of a
            backup recovery,
          * a service has an incident history; hard-deleting would either
            orphan those rows or cascade-destroy the record of what broke and
            what fixed it,
          * regulated industries frequently require retention.

        What it costs: every read must exclude deleted rows. That filter
        lives in the repository and nowhere else, so it cannot be forgotten
        one query at a time.

        Deleted rows are excluded here too, so deleting twice raises
        NotFoundError on the second call — the row is not visible any more.
        """
        service = await self._get_locked(service_id)
        # An open incident on a service nobody can see is an incident nobody
        # can close.
        await self._refuse_if_unresolved(service, "deleted")

        # Timestamp generated here rather than by the database, because this
        # is one UPDATE among possibly several in the transaction and they
        # should all record the same instant.
        # Timezone-AWARE, always. The column is TIMESTAMPTZ; storing a naive
        # datetime would make the instant ambiguous the moment this runs
        # anywhere other than a UTC server.
        service.deleted_at = datetime.now(timezone.utc)
        await self._session.commit()
        logger.info("Soft-deleted service id=%s slug=%s", service_id, service.slug)

    async def restore(self, service_id: int) -> Service:
        """Undo a soft delete.

        The entire payoff for soft deletion, and the reason it is worth its
        cost. Note `include_deleted=True`: this is one of the few operations
        that must see rows the rest of the application cannot.

        The slug may have been reused while this service was deleted — the
        partial unique index only covers live rows — so restoring can
        conflict. We check for that and return a 409 rather than letting the
        database raise a duplicate-key error the user cannot interpret.
        """
        service = await self._repository.get_by_id(service_id, include_deleted=True)
        if service is None:
            raise NotFoundError("Service", service_id)

        if service.deleted_at is None:
            # Idempotent: restoring a live service is a no-op, not an error.
            return service

        clash = await self._repository.get_by_slug(service.slug)
        if clash is not None:
            raise ConflictError(
                f"Cannot restore: slug '{service.slug}' is now used by service "
                f"{clash.id}.",
                field="slug",
            )

        service.deleted_at = None
        await self._session.commit()
        await self._session.refresh(service)
        logger.info("Restored service id=%s slug=%s", service.id, service.slug)
        return service

    # --- Helpers ------------------------------------------------------------

    async def _get_locked(self, service_id: int) -> Service:
        """Like get(), but nobody can open or resolve an incident meanwhile.

        Without the lock, "it has no open incidents, retire it" and "open an
        incident on it" can both succeed, because each one looked before the
        other had finished.
        """
        service = await self._repository.get_for_update(service_id)
        if service is None:
            raise NotFoundError("Service", service_id)
        return service

    async def _refuse_if_unresolved(
        self,
        service: Service,
        action: str,
        severity: IncidentSeverity | None = None,
    ) -> None:
        count = await self._incidents.count(
            service_id=service.id, severity=severity, resolved=False
        )
        if count == 0:
            return

        kind = f"{severity.value} incident" if severity else "incident"
        raise BusinessRuleError(
            f"'{service.slug}' cannot be {action} with {count} unresolved "
            f"{kind}{'' if count == 1 else 's'}. Resolve "
            f"{'it' if count == 1 else 'them'} first."
        )
