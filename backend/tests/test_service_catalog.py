"""Unit tests for ServiceCatalog — no database, no HTTP.

WHY A FAKE REPOSITORY

This is the payoff for the layered architecture. ServiceCatalog depends on a
ServiceRepository, so we can hand it a fake and test the BUSINESS RULES in
microseconds without Postgres running.

If the service built its own queries, none of this would be possible: every
test of a business rule would need a database, and the suite would be slow
enough that people stop running it.

Note also what is NOT here: no HTTP status codes. The service raises domain
exceptions; whether NotFoundError becomes a 404 is tested at the API level,
in test_services_api.py. Each layer is tested at its own boundary.

And no locks. A fake cannot lock anything, so whether two people can get in
each other's way is tested against real Postgres in test_incidents_api.py.
"""

from collections.abc import Sequence

import pytest

from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.models.incident import IncidentSeverity
from app.models.service import (
    ALLOWED_STATUS_TRANSITIONS,
    Service,
    ServiceCriticality,
    ServiceStatus,
    ServiceType,
)
from app.schemas.service import ServiceCreate, ServiceUpdate
from app.services.catalog import ServiceCatalog


class FakeRepository:
    """An in-memory stand-in for ServiceRepository.

    It implements the same method names the service calls, and nothing else.
    That is the definition of a good test double: it satisfies the collaborator
    contract without reimplementing the collaborator.
    """

    def __init__(self, services: list[Service] | None = None) -> None:
        self.services = services or []
        self.added: list[Service] = []
        self.deleted: list[Service] = []

    async def get_by_id(
        self, service_id: int, *, include_deleted: bool = False
    ) -> Service | None:
        # Mirrors the real repository: soft-deleted rows are invisible unless
        # explicitly requested. A fake that does NOT reproduce this would let
        # service tests pass while production returned deleted services.
        return next(
            (
                a
                for a in self.services
                if a.id == service_id and (include_deleted or a.deleted_at is None)
            ),
            None,
        )

    async def get_for_update(self, service_id: int) -> Service | None:
        return await self.get_by_id(service_id)

    async def get_by_slug(
        self, slug: str, *, include_deleted: bool = False
    ) -> Service | None:
        return next(
            (
                a
                for a in self.services
                if a.slug == slug and (include_deleted or a.deleted_at is None)
            ),
            None,
        )

    async def list(self, **kwargs: object) -> Sequence[Service]:
        return [a for a in self.services if a.deleted_at is None]

    async def count(self, **kwargs: object) -> int:
        return len([a for a in self.services if a.deleted_at is None])

    def add(self, service: Service) -> Service:
        self.added.append(service)
        self.services.append(service)
        return service

    async def hard_delete(self, service: Service) -> None:
        self.deleted.append(service)
        self.services.remove(service)


class FakeIncidents:
    """Answers the one question the catalog asks: how many are unresolved?"""

    def __init__(self, *unresolved: IncidentSeverity) -> None:
        self.unresolved = unresolved

    async def count(
        self,
        *,
        service_id: int | None = None,
        severity: IncidentSeverity | None = None,
        resolved: bool | None = None,
    ) -> int:
        assert resolved is False, "the rules are only about unresolved incidents"
        return len(
            [s for s in self.unresolved if severity is None or s is severity]
        )


class FakeSession:
    """Records transaction calls so tests can assert on them."""

    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.refreshed: list[object] = []

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def refresh(self, obj: object) -> None:
        self.refreshed.append(obj)


def make_service(service_id: int = 1, slug: str = "checkout-api") -> Service:
    return Service(
        id=service_id,
        slug=slug,
        name="Checkout API",
        service_type=ServiceType.API,
        team="Payments",
        criticality=ServiceCriticality.MEDIUM,
        # Set explicitly. Column defaults are applied by the DATABASE on
        # insert, and these objects are never inserted — so without this the
        # attribute would be Unset rather than None and every soft-delete
        # check would misbehave.
        status=ServiceStatus.HEALTHY,
        deleted_at=None,
    )


def make_payload(slug: str = "orders-db") -> ServiceCreate:
    return ServiceCreate(
        slug=slug,
        name="Orders database",
        service_type=ServiceType.DATABASE,
        team="Platform",
    )


def make_catalog(
    session: FakeSession, *services: Service, incidents: FakeIncidents | None = None
) -> ServiceCatalog:
    return ServiceCatalog(
        FakeRepository(list(services)), incidents or FakeIncidents(), session
    )


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


# --- get --------------------------------------------------------------------


async def test_get_returns_the_service(session: FakeSession) -> None:
    service = make_service()
    catalog = make_catalog(session, service)

    assert await catalog.get(1) is service


async def test_get_raises_not_found_for_a_missing_id(session: FakeSession) -> None:
    """The SERVICE decides that absence is an error.

    The repository returns None — a neutral fact about data. Turning that
    into an exception is a business judgement, which is why it lives here.
    """
    catalog = make_catalog(session)

    with pytest.raises(NotFoundError) as exc_info:
        await catalog.get(999)

    assert exc_info.value.resource == "Service"
    assert exc_info.value.identifier == 999


# --- create -----------------------------------------------------------------


async def test_create_persists_and_commits(session: FakeSession) -> None:
    repository = FakeRepository([])
    catalog = ServiceCatalog(repository, FakeIncidents(), session)

    service = await catalog.create(make_payload())

    assert service.slug == "orders-db"
    assert repository.added == [service]
    # Exactly one commit: the whole operation is ONE transaction.
    assert session.commits == 1


async def test_create_rejects_a_duplicate_slug(session: FakeSession) -> None:
    """409, not 400. The payload is valid; the world makes it impossible."""
    repository = FakeRepository([make_service(slug="orders-db")])
    catalog = ServiceCatalog(repository, FakeIncidents(), session)

    with pytest.raises(ConflictError) as exc_info:
        await catalog.create(make_payload(slug="orders-db"))

    assert exc_info.value.field == "slug"
    # Nothing was written and nothing was committed.
    assert repository.added == []
    assert session.commits == 0


# --- update -----------------------------------------------------------------


async def test_update_applies_only_the_fields_that_were_sent(
    session: FakeSession,
) -> None:
    """THE MOST IMPORTANT TEST IN THIS FILE.

    This is what `exclude_unset=True` buys. ServiceUpdate has six optional
    fields; the client sent one. Every other field must be untouched.

    Without exclude_unset, the five unsent fields would arrive as None and
    this PATCH would silently wipe the name, the URL, the notes and the rest.
    That bug destroys data and produces no error.
    """
    service = make_service()
    service.url = "https://api.example.com"
    service.notes = "Moved to the new cluster in May"
    catalog = make_catalog(session, service)

    updated = await catalog.update(1, ServiceUpdate(team="Platform"))

    assert updated.team == "Platform"
    assert updated.url == "https://api.example.com"             # untouched
    assert updated.notes == "Moved to the new cluster in May"   # untouched
    assert updated.name == "Checkout API"                       # untouched


async def test_update_can_explicitly_clear_a_field(session: FakeSession) -> None:
    """Sending null must CLEAR a field, not be ignored.

    This is the other half of exclude_unset: "not sent" and "sent as null"
    are different intentions, and the API must honour both.
    """
    service = make_service()
    service.url = "https://api.example.com"
    catalog = make_catalog(session, service)

    updated = await catalog.update(1, ServiceUpdate(url=None))

    assert updated.url is None


async def test_update_with_an_empty_body_does_not_commit(
    session: FakeSession,
) -> None:
    """No changes means no write — so updated_at is not bumped.

    Bumping a timestamp for a request that changed nothing corrupts audit
    trails and triggers pointless cache invalidation downstream.
    """
    catalog = make_catalog(session, make_service())

    await catalog.update(1, ServiceUpdate())

    assert session.commits == 0


async def test_update_raises_not_found_for_a_missing_id(
    session: FakeSession,
) -> None:
    catalog = make_catalog(session)

    with pytest.raises(NotFoundError):
        await catalog.update(999, ServiceUpdate(name="New"))


# --- delete -----------------------------------------------------------------


async def test_delete_is_soft(session: FakeSession) -> None:
    """The row must SURVIVE, marked rather than destroyed.

    `repository.deleted` staying empty is the assertion that matters: if
    someone "simplifies" the service back to a hard delete, this fails.
    """
    service = make_service()
    repository = FakeRepository([service])
    catalog = ServiceCatalog(repository, FakeIncidents(), session)

    await catalog.delete(1)

    assert service.deleted_at is not None
    assert repository.deleted == []          # nothing was physically removed
    assert service in repository.services        # the row is still there
    assert session.commits == 1


async def test_deleted_services_are_invisible(session: FakeSession) -> None:
    """After deletion the service must not be reachable through normal reads."""
    service = make_service()
    catalog = make_catalog(session, service)

    await catalog.delete(1)

    with pytest.raises(NotFoundError):
        await catalog.get(1)


async def test_delete_raises_not_found_for_a_missing_id(
    session: FakeSession,
) -> None:
    catalog = make_catalog(session)

    with pytest.raises(NotFoundError):
        await catalog.delete(999)


# --- restore ----------------------------------------------------------------


async def test_restore_brings_a_deleted_service_back(session: FakeSession) -> None:
    service = make_service()
    catalog = make_catalog(session, service)
    await catalog.delete(1)

    restored = await catalog.restore(1)

    assert restored.deleted_at is None
    assert await catalog.get(1) is service


async def test_restore_is_idempotent_for_a_live_service(
    session: FakeSession,
) -> None:
    """Restoring something that was never deleted is a no-op, not an error.

    Idempotence matters for retries: a client whose request timed out should
    be able to send it again without needing to know whether it landed.
    """
    service = make_service()
    catalog = make_catalog(session, service)

    assert await catalog.restore(1) is service
    assert session.commits == 0


async def test_restore_conflicts_when_the_slug_was_reused(
    session: FakeSession,
) -> None:
    """THE SOFT-DELETE EDGE CASE.

    Deleting checkout-api frees the slug, because the unique index only covers
    live rows. Someone creates a new checkout-api. Restoring the old one would
    now put two live services on the same slug — so it must 409, with a message
    naming the service that took the slug.

    Without this check the database raises a duplicate-key error the user
    cannot possibly interpret.
    """
    original = make_service(service_id=1, slug="checkout-api")
    repository = FakeRepository([original])
    catalog = ServiceCatalog(repository, FakeIncidents(), session)
    await catalog.delete(1)

    repository.services.append(make_service(service_id=2, slug="checkout-api"))

    with pytest.raises(ConflictError) as exc_info:
        await catalog.restore(1)

    assert exc_info.value.field == "slug"


# --- status transitions -----------------------------------------------------


async def test_status_can_move_from_healthy_to_down(
    session: FakeSession,
) -> None:
    service = make_service()
    catalog = make_catalog(session, service)

    updated = await catalog.change_status(1, ServiceStatus.DOWN)

    assert updated.status is ServiceStatus.DOWN
    assert session.commits == 1


async def test_status_cannot_leave_retired(session: FakeSession) -> None:
    """RETIRED is terminal.

    What was switched off does not come back; its replacement is a new service
    with its own history. No database constraint can express this — it is a
    pure domain rule, which is exactly why it lives in the catalog.
    """
    service = make_service()
    service.status = ServiceStatus.RETIRED
    catalog = make_catalog(session, service)

    with pytest.raises(BusinessRuleError) as exc_info:
        await catalog.change_status(1, ServiceStatus.HEALTHY)

    assert "terminal" in str(exc_info.value)
    assert session.commits == 0


async def test_status_change_to_the_same_status_is_a_no_op(
    session: FakeSession,
) -> None:
    """Not an error. A retried request should succeed, not 422."""
    service = make_service()
    catalog = make_catalog(session, service)

    result = await catalog.change_status(1, ServiceStatus.HEALTHY)

    assert result is service
    assert session.commits == 0


async def test_every_status_has_a_transition_rule() -> None:
    """Guards the state machine against a half-finished addition.

    Add a fourth ServiceStatus and forget to give it an entry, and
    change_status would raise KeyError — a 500, not a 422. This test fails
    the moment the map and the enum disagree.
    """
    assert set(ALLOWED_STATUS_TRANSITIONS) == set(ServiceStatus)


# --- What an unresolved incident prevents -----------------------------------


@pytest.mark.parametrize("severity", list(IncidentSeverity))
async def test_a_service_cannot_be_retired_with_an_unresolved_incident(
    session: FakeSession, severity: IncidentSeverity
) -> None:
    catalog = make_catalog(
        session, make_service(), incidents=FakeIncidents(severity)
    )

    with pytest.raises(BusinessRuleError) as exc_info:
        await catalog.change_status(1, ServiceStatus.RETIRED)

    assert "1 unresolved incident." in str(exc_info.value)
    assert session.commits == 0


async def test_a_service_cannot_be_deleted_with_an_unresolved_incident(
    session: FakeSession,
) -> None:
    """Otherwise the incident stays open for ever: its service is gone, so
    nobody can reach it to close it."""
    service = make_service()
    incidents = FakeIncidents(IncidentSeverity.WARNING, IncidentSeverity.WARNING)
    catalog = make_catalog(session, service, incidents=incidents)

    with pytest.raises(BusinessRuleError) as exc_info:
        await catalog.delete(1)

    assert "2 unresolved incidents." in str(exc_info.value)
    assert service.deleted_at is None
    assert session.commits == 0


async def test_a_service_cannot_be_marked_healthy_during_a_critical_incident(
    session: FakeSession,
) -> None:
    """A green light over a broken service is worse than no light at all."""
    service = make_service()
    service.status = ServiceStatus.DOWN
    incidents = FakeIncidents(IncidentSeverity.CRITICAL)
    catalog = make_catalog(session, service, incidents=incidents)

    with pytest.raises(BusinessRuleError):
        await catalog.change_status(1, ServiceStatus.HEALTHY)

    assert service.status is ServiceStatus.DOWN


async def test_a_warning_does_not_keep_a_service_down(
    session: FakeSession,
) -> None:
    """The rule must not be over-broad: a warning never made it unhealthy."""
    service = make_service()
    service.status = ServiceStatus.DOWN
    incidents = FakeIncidents(IncidentSeverity.WARNING)
    catalog = make_catalog(session, service, incidents=incidents)

    updated = await catalog.change_status(1, ServiceStatus.HEALTHY)

    assert updated.status is ServiceStatus.HEALTHY
