"""End-to-end tests for incidents: the lifecycle, the rules and the races.

Marked `integration`: these need real Postgres. Most of what matters here is
something only a database can answer — how many queries were sent, which
constraint fired, and what happens when two people press a button at once.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.core.exceptions import BusinessRuleError, ConflictError
from app.models.incident import Incident, IncidentSeverity, IncidentStatus
from app.models.service import Service, ServiceStatus, ServiceType
from app.models.user import User, UserRole
from app.repositories.incident import IncidentRepository
from app.repositories.service import ServiceRepository
from app.schemas.incident import IncidentCreate
from app.services.catalog import ServiceCatalog
from app.services.incident import IncidentService
from tests.conftest import auth_header, create_user_directly, login

pytestmark = pytest.mark.integration

SERVICES = "/api/v1/services"
INCIDENTS = "/api/v1/incidents"


async def make_service(client: AsyncClient, slug: str = "checkout-api") -> int:
    response = await client.post(
        SERVICES,
        json={
            "slug": slug,
            "name": "Checkout API",
            "service_type": "api",
            "team": "Payments",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def payload(**overrides: object) -> dict[str, object]:
    return {
        "title": "Checkout returns 502",
        "severity": "critical",
        **overrides,
    }


async def open_incident(
    client: AsyncClient, service_id: int, **overrides: object
) -> dict:
    response = await client.post(
        f"{SERVICES}/{service_id}/incidents", json=payload(**overrides)
    )
    assert response.status_code == 201, response.text
    return response.json()


async def resolve(client: AsyncClient, incident_id: int, how: str = "Rolled back."):
    return await client.post(
        f"{INCIDENTS}/{incident_id}/resolve", json={"resolution": how}
    )


async def status_of(client: AsyncClient, service_id: int) -> str:
    return (await client.get(f"{SERVICES}/{service_id}")).json()["status"]


async def sign_in_as_somebody_else(
    client: AsyncClient, session: AsyncSession, *, name: str = "Ravi Kumar"
) -> User:
    """Swap the client over to a second engineer."""
    user = await create_user_directly(
        session, email="ravi@example.com", role=UserRole.ENGINEER, full_name=name
    )
    tokens = await login(client, user.email)
    client.headers.update(auth_header(tokens["access_token"]))
    return user


# --- Opening ----------------------------------------------------------------


async def test_opening_an_incident(lead_client: AsyncClient) -> None:
    service_id = await make_service(lead_client)

    incident = await open_incident(
        lead_client, service_id, description="Started after the last deploy."
    )

    assert incident["status"] == "open"
    assert incident["severity"] == "critical"
    assert incident["opened_by"]["full_name"] == "Test User"
    assert incident["opened_at"] is not None
    # Nobody has picked it up yet, and it says so rather than leaving it out.
    assert incident["acknowledged_by"] is None
    assert incident["resolved_by"] is None
    assert incident["resolution"] is None


async def test_a_critical_incident_marks_the_service_down(
    lead_client: AsyncClient,
) -> None:
    """TWO WRITES, ONE TRANSACTION. "There is a critical incident" and "the
    service is healthy" must never both be true."""
    service_id = await make_service(lead_client)

    incident = await open_incident(lead_client, service_id)

    assert await status_of(lead_client, service_id) == "down"
    # And the response already says so, so no screen has to ask twice.
    assert incident["service"]["status"] == "down"


async def test_a_warning_leaves_the_service_healthy(
    lead_client: AsyncClient,
) -> None:
    """The rule must not be over-broad."""
    service_id = await make_service(lead_client)

    await open_incident(lead_client, service_id, severity="warning")

    assert await status_of(lead_client, service_id) == "healthy"


async def test_who_opened_it_comes_from_the_token(
    lead_client: AsyncClient,
) -> None:
    """Identity is never taken from the request body."""
    service_id = await make_service(lead_client)

    response = await lead_client.post(
        f"{SERVICES}/{service_id}/incidents", json=payload(opened_by_id=9999)
    )

    assert response.status_code == 422


@pytest.mark.parametrize("field", ["status", "service_id", "resolved_at"])
async def test_an_incident_cannot_be_opened_half_finished(
    lead_client: AsyncClient, field: str
) -> None:
    """An incident that starts out resolved would never have needed a fix."""
    service_id = await make_service(lead_client)

    response = await lead_client.post(
        f"{SERVICES}/{service_id}/incidents", json=payload(**{field: "resolved"})
    )

    assert response.status_code == 422


@pytest.mark.parametrize("title", ["", "  ", "ab", "    ab    ", "x" * 201])
async def test_a_title_has_to_say_something(
    lead_client: AsyncClient, title: str
) -> None:
    service_id = await make_service(lead_client)

    response = await lead_client.post(
        f"{SERVICES}/{service_id}/incidents", json=payload(title=title)
    )

    assert response.status_code == 422


async def test_an_incident_can_be_written_up_afterwards(
    lead_client: AsyncClient,
) -> None:
    service_id = await make_service(lead_client)

    incident = await open_incident(
        lead_client, service_id, opened_at="2026-01-05T09:30:00+05:30"
    )

    # Stored as an instant, so 09:30 in India is 04:00 in UTC.
    opened_at = datetime.fromisoformat(incident["opened_at"].replace("Z", "+00:00"))
    assert opened_at == datetime(2026, 1, 5, 4, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "opened_at", ["2099-01-01T00:00:00Z", "2026-01-05T09:30:00"]
)
async def test_a_start_time_that_cannot_be_trusted_is_rejected(
    lead_client: AsyncClient, opened_at: str
) -> None:
    """One is in the future. The other has no time zone, so it means a
    different moment on every machine that reads it."""
    service_id = await make_service(lead_client)

    response = await lead_client.post(
        f"{SERVICES}/{service_id}/incidents", json=payload(opened_at=opened_at)
    )

    assert response.status_code == 422


async def test_opening_one_on_an_unknown_service_is_a_404(
    lead_client: AsyncClient,
) -> None:
    """404, not a 500 from a foreign-key violation."""
    response = await lead_client.post(
        f"{SERVICES}/999999/incidents", json=payload()
    )

    assert response.status_code == 404


async def test_a_deleted_service_cannot_have_incidents(
    lead_client: AsyncClient,
) -> None:
    service_id = await make_service(lead_client)
    await lead_client.delete(f"{SERVICES}/{service_id}")

    response = await lead_client.post(
        f"{SERVICES}/{service_id}/incidents", json=payload()
    )

    assert response.status_code == 404


async def test_a_retired_service_cannot_have_incidents(
    lead_client: AsyncClient,
) -> None:
    """A domain rule: what is switched off cannot break."""
    service_id = await make_service(lead_client)
    await lead_client.patch(
        f"{SERVICES}/{service_id}/status", json={"status": "retired"}
    )

    response = await lead_client.post(
        f"{SERVICES}/{service_id}/incidents", json=payload()
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "business_rule_violation"


# --- Picking up -------------------------------------------------------------


async def test_acknowledging_says_who_has_it(
    lead_client: AsyncClient, db_session: AsyncSession
) -> None:
    incident = await open_incident(lead_client, await make_service(lead_client))
    ravi = await sign_in_as_somebody_else(lead_client, db_session)

    response = await lead_client.post(f"{INCIDENTS}/{incident['id']}/acknowledge")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "acknowledged"
    assert body["acknowledged_by"] == {"id": ravi.id, "full_name": "Ravi Kumar"}
    assert body["acknowledged_at"] is not None
    # The person who noticed it is still the person who noticed it.
    assert body["opened_by"]["full_name"] == "Test User"


async def test_acknowledging_does_not_fix_anything(
    lead_client: AsyncClient,
) -> None:
    service_id = await make_service(lead_client)
    incident = await open_incident(lead_client, service_id)

    await lead_client.post(f"{INCIDENTS}/{incident['id']}/acknowledge")

    assert await status_of(lead_client, service_id) == "down"


async def test_an_incident_that_is_taken_says_who_has_it(
    lead_client: AsyncClient, db_session: AsyncSession
) -> None:
    """409, with a NAME in it. Two people fixing the same thing at once is what
    this button exists to prevent, and the next step is to talk to them."""
    incident = await open_incident(lead_client, await make_service(lead_client))
    await lead_client.post(f"{INCIDENTS}/{incident['id']}/acknowledge")
    await sign_in_as_somebody_else(lead_client, db_session)

    response = await lead_client.post(f"{INCIDENTS}/{incident['id']}/acknowledge")

    assert response.status_code == 409
    assert response.json()["error"]["message"] == "Test User is already on it."
    unchanged = (await lead_client.get(f"{INCIDENTS}/{incident['id']}")).json()
    assert unchanged["acknowledged_by"]["full_name"] == "Test User"


async def test_acknowledging_twice_yourself_is_fine(
    lead_client: AsyncClient,
) -> None:
    """A double click, or a retry after a timeout. They do have it."""
    incident = await open_incident(lead_client, await make_service(lead_client))
    url = f"{INCIDENTS}/{incident['id']}/acknowledge"
    first = (await lead_client.post(url)).json()

    second = await lead_client.post(url)

    assert second.status_code == 200
    # Still the first time, or "how long until somebody looked?" would change
    # with every extra click.
    assert second.json()["acknowledged_at"] == first["acknowledged_at"]


async def test_a_resolved_incident_cannot_be_picked_up(
    lead_client: AsyncClient,
) -> None:
    incident = await open_incident(lead_client, await make_service(lead_client))
    await resolve(lead_client, incident["id"])

    response = await lead_client.post(f"{INCIDENTS}/{incident['id']}/acknowledge")

    assert response.status_code == 422


# --- Resolving --------------------------------------------------------------


async def test_resolving_records_who_when_and_how(
    lead_client: AsyncClient,
) -> None:
    incident = await open_incident(lead_client, await make_service(lead_client))
    await lead_client.post(f"{INCIDENTS}/{incident['id']}/acknowledge")

    response = await resolve(
        lead_client, incident["id"], "  Rolled back deploy 4182.  "
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "resolved"
    assert body["resolution"] == "Rolled back deploy 4182."
    assert body["resolved_by"]["full_name"] == "Test User"
    assert body["resolved_at"] >= body["acknowledged_at"] >= body["opened_at"]


async def test_resolving_the_last_critical_incident_ends_the_outage(
    lead_client: AsyncClient,
) -> None:
    service_id = await make_service(lead_client)
    incident = await open_incident(lead_client, service_id)

    body = (await resolve(lead_client, incident["id"])).json()

    assert body["service"]["status"] == "healthy"
    assert await status_of(lead_client, service_id) == "healthy"


async def test_a_service_stays_down_until_every_critical_incident_is_resolved(
    lead_client: AsyncClient,
) -> None:
    service_id = await make_service(lead_client)
    first = await open_incident(lead_client, service_id)
    second = await open_incident(lead_client, service_id, title="Refunds fail too")

    assert (await resolve(lead_client, first["id"])).json()["service"][
        "status"
    ] == "down"
    assert (await resolve(lead_client, second["id"])).json()["service"][
        "status"
    ] == "healthy"


async def test_an_open_warning_does_not_keep_a_service_down(
    lead_client: AsyncClient,
) -> None:
    service_id = await make_service(lead_client)
    await open_incident(lead_client, service_id, severity="warning")
    critical = await open_incident(lead_client, service_id)

    await resolve(lead_client, critical["id"])

    assert await status_of(lead_client, service_id) == "healthy"


async def test_resolving_a_warning_does_not_undo_a_status_set_by_hand(
    lead_client: AsyncClient,
) -> None:
    """A lead marked it as down for planned work. Closing an unrelated warning
    must not announce that it is back."""
    service_id = await make_service(lead_client)
    warning = await open_incident(lead_client, service_id, severity="warning")
    await lead_client.patch(
        f"{SERVICES}/{service_id}/status", json={"status": "down"}
    )

    await resolve(lead_client, warning["id"])

    assert await status_of(lead_client, service_id) == "down"


@pytest.mark.parametrize("body", [{}, {"resolution": ""}, {"resolution": "   "}])
async def test_resolving_requires_saying_what_fixed_it(
    lead_client: AsyncClient, body: dict[str, str]
) -> None:
    """THE ONE FIELD NOBODY WANTS TO FILL IN, and the only one that helps the
    next person to see the same problem."""
    service_id = await make_service(lead_client)
    incident = await open_incident(lead_client, service_id)

    response = await lead_client.post(
        f"{INCIDENTS}/{incident['id']}/resolve", json=body
    )

    assert response.status_code == 422
    assert await status_of(lead_client, service_id) == "down"


async def test_the_first_explanation_is_kept(
    lead_client: AsyncClient, db_session: AsyncSession
) -> None:
    incident = await open_incident(lead_client, await make_service(lead_client))
    await resolve(lead_client, incident["id"], "Rolled back.")
    await sign_in_as_somebody_else(lead_client, db_session)

    response = await resolve(lead_client, incident["id"], "No idea.")

    assert response.status_code == 409
    assert "Test User" in response.json()["error"]["message"]
    kept = (await lead_client.get(f"{INCIDENTS}/{incident['id']}")).json()
    assert kept["resolution"] == "Rolled back."


@pytest.mark.parametrize("action", ["acknowledge", "resolve"])
async def test_an_unknown_incident_is_a_404(
    lead_client: AsyncClient, action: str
) -> None:
    response = await lead_client.post(
        f"{INCIDENTS}/999999/{action}", json={"resolution": "Rolled back."}
    )

    assert response.status_code == 404


# --- What an unresolved incident prevents -----------------------------------


async def test_a_service_with_an_open_incident_cannot_be_retired_or_deleted(
    lead_client: AsyncClient,
) -> None:
    service_id = await make_service(lead_client)
    incident = await open_incident(lead_client, service_id, severity="warning")
    retire = {"status": "retired"}
    url = f"{SERVICES}/{service_id}"

    refused = await lead_client.patch(f"{url}/status", json=retire)
    assert refused.status_code == 422
    assert "1 unresolved incident" in refused.json()["error"]["message"]
    assert (await lead_client.delete(url)).status_code == 422

    await resolve(lead_client, incident["id"])
    assert (await lead_client.patch(f"{url}/status", json=retire)).status_code == 200
    assert (await lead_client.delete(url)).status_code == 204


async def test_a_service_cannot_be_called_healthy_during_an_outage(
    lead_client: AsyncClient,
) -> None:
    service_id = await make_service(lead_client)
    await open_incident(lead_client, service_id)

    response = await lead_client.patch(
        f"{SERVICES}/{service_id}/status", json={"status": "healthy"}
    )

    assert response.status_code == 422
    assert await status_of(lead_client, service_id) == "down"


# --- Reading ----------------------------------------------------------------


async def test_the_list_covers_every_service_newest_first(
    lead_client: AsyncClient,
) -> None:
    """Somebody who has just been woken up does not know which service to look
    at. That is what they came to find out."""
    checkout = await make_service(lead_client)
    orders = await make_service(lead_client, "orders-db")
    for service_id, day in (
        (checkout, "01-01"),
        (orders, "03-01"),
        (checkout, "02-01"),
    ):
        await open_incident(
            lead_client, service_id, title=day, opened_at=f"2026-{day}T09:00:00Z"
        )

    body = (await lead_client.get(INCIDENTS)).json()

    assert body["total"] == 3
    assert [i["title"] for i in body["items"]] == ["03-01", "02-01", "01-01"]
    assert [i["service"]["slug"] for i in body["items"]] == [
        "orders-db",
        "checkout-api",
        "checkout-api",
    ]


async def test_the_list_filters_by_state_and_severity(
    lead_client: AsyncClient,
) -> None:
    service_id = await make_service(lead_client)
    done = await open_incident(lead_client, service_id, title="Done")
    taken = await open_incident(lead_client, service_id, title="Taken")
    await open_incident(lead_client, service_id, title="New", severity="warning")
    await resolve(lead_client, done["id"])
    await lead_client.post(f"{INCIDENTS}/{taken['id']}/acknowledge")

    async def titles(query: str) -> tuple[list[str], int]:
        body = (await lead_client.get(f"{INCIDENTS}?{query}")).json()
        return sorted(i["title"] for i in body["items"]), body["total"]

    # Acknowledged is not finished, so it is still in the on-call view.
    assert await titles("state=unresolved") == (["New", "Taken"], 2)
    assert await titles("state=resolved") == (["Done"], 1)
    assert await titles("severity=critical") == (["Done", "Taken"], 2)
    assert await titles("state=unresolved&severity=critical") == (["Taken"], 1)
    assert await titles("") == (["Done", "New", "Taken"], 3)
    assert (await lead_client.get(f"{INCIDENTS}?state=open")).status_code == 422


async def test_a_services_history_leaves_out_other_services(
    lead_client: AsyncClient,
) -> None:
    checkout = await make_service(lead_client)
    orders = await make_service(lead_client, "orders-db")
    await open_incident(lead_client, checkout)
    await open_incident(lead_client, orders, title="Disk full")

    body = (await lead_client.get(f"{SERVICES}/{orders}/incidents")).json()

    assert body["total"] == 1
    assert body["items"][0]["title"] == "Disk full"


async def test_the_history_of_an_unknown_service_is_a_404(
    lead_client: AsyncClient,
) -> None:
    """404, not an empty page. "Nothing ever broke here" and "there is no such
    service" are different answers."""
    response = await lead_client.get(f"{SERVICES}/999999/incidents")

    assert response.status_code == 404


async def test_an_incident_does_not_reveal_email_addresses(
    lead_client: AsyncClient,
) -> None:
    """PersonSummary, not UserRead. A name is all anyone reading it needs."""
    incident = await open_incident(lead_client, await make_service(lead_client))
    await resolve(lead_client, incident["id"])

    body = (await lead_client.get(INCIDENTS)).text

    assert "Test User" in body
    assert "lead@example.com" not in body
    assert "is_active" not in body


async def test_the_service_list_shows_unresolved_incidents(
    lead_client: AsyncClient,
) -> None:
    checkout = await make_service(lead_client)
    await make_service(lead_client, "orders-db")
    done = await open_incident(lead_client, checkout)
    await open_incident(lead_client, checkout)
    await open_incident(lead_client, checkout, severity="warning")
    await resolve(lead_client, done["id"])

    items = (await lead_client.get(SERVICES)).json()["items"]

    assert {i["slug"]: i["unresolved_incidents"] for i in items} == {
        "checkout-api": 2,
        "orders-db": 0,
    }


# --- Permissions ------------------------------------------------------------


async def test_every_endpoint_requires_a_token(api_client: AsyncClient) -> None:
    for method, url in (
        ("GET", INCIDENTS),
        ("GET", f"{INCIDENTS}/1"),
        ("GET", f"{SERVICES}/1/incidents"),
        ("POST", f"{SERVICES}/1/incidents"),
        ("POST", f"{INCIDENTS}/1/acknowledge"),
        ("POST", f"{INCIDENTS}/1/resolve"),
    ):
        response = await api_client.request(method, url)
        assert response.status_code == 401, f"{method} {url} let a stranger in"


async def test_an_engineer_can_handle_an_incident_from_start_to_finish(
    lead_client: AsyncClient, db_session: AsyncSession
) -> None:
    """The person who notices an outage is rarely the one with the right role.
    An engineer who may not edit the list of services may still save one."""
    service_id = await make_service(lead_client)
    await sign_in_as_somebody_else(lead_client, db_session)

    incident = await open_incident(lead_client, service_id)
    taken = await lead_client.post(f"{INCIDENTS}/{incident['id']}/acknowledge")
    closed = await resolve(lead_client, incident["id"])

    assert (taken.status_code, closed.status_code) == (200, 200)
    assert closed.json()["service"]["status"] == "healthy"


# --- How many queries -------------------------------------------------------


@asynccontextmanager
async def counting_selects(session: AsyncSession) -> AsyncIterator[list[str]]:
    """Collect the SELECTs this test's connection sends.

    get_bind() returns a CONNECTION, not an Engine: the db_session fixture
    binds the session to one, which is what makes the per-test rollback work.
    SQLAlchemy's events accept that directly.
    """
    selects: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", record)
    try:
        yield selects
    finally:
        event.remove(bind, "before_cursor_execute", record)


async def test_the_lists_do_not_send_a_query_per_row(
    lead_client: AsyncClient, db_session: AsyncSession
) -> None:
    """THE N+1 TEST, and one reason this file needs a real database.

    Every incident shows its service and up to three people. Loading those one
    row at a time is 80 extra queries for a page of 20: invisible with three
    rows in development, and 100 ms of pure waiting in production.

    An assertion that "it works" could never catch this. What has to hold is
    the SHAPE: twenty rows must cost exactly as many queries as one.
    """

    async def cost(url: str, rows: int) -> int:
        async with counting_selects(db_session) as selects:
            body = (await lead_client.get(url)).json()
        assert len(body["items"]) == rows
        return len(selects)

    async def add_a_service_with_an_incident(number: int) -> None:
        service_id = await make_service(lead_client, f"api-{number}")
        incident = await open_incident(lead_client, service_id)
        await lead_client.post(f"{INCIDENTS}/{incident['id']}/acknowledge")

    await add_a_service_with_an_incident(0)
    one_incident = await cost(INCIDENTS, rows=1)
    one_service = await cost(SERVICES, rows=1)

    for number in range(1, 20):
        await add_a_service_with_an_incident(number)

    assert await cost(INCIDENTS, rows=20) == one_incident
    assert await cost(SERVICES, rows=20) == one_service


# --- What the database itself refuses ---------------------------------------


@pytest.mark.parametrize(
    ("constraint", "values"),
    [
        ("acknowledged_has_owner", {"status": IncidentStatus.ACKNOWLEDGED}),
        ("resolved_has_details", {"status": IncidentStatus.RESOLVED}),
        ("resolved_has_details", {"resolution": "Fixed, but not closed?"}),
    ],
)
async def test_a_half_finished_row_cannot_be_saved(
    db_session: AsyncSession, constraint: str, values: dict[str, object]
) -> None:
    """The application never writes these. A script, a migration or a psql
    session at 3 a.m. might, and "resolved by nobody, for no reason" would
    then sit in the history looking like everything else."""
    user = await create_user_directly(
        db_session, email="a@example.com", role=UserRole.ENGINEER
    )
    service = Service(
        slug="checkout-api", name="Checkout", service_type=ServiceType.API, team="Pay"
    )
    db_session.add(service)
    await db_session.flush()
    db_session.add(
        Incident(
            service_id=service.id,
            title="Broken",
            severity=IncidentSeverity.CRITICAL,
            opened_by_id=user.id,
            **values,
        )
    )

    with pytest.raises(IntegrityError, match=f"ck_incidents_{constraint}"):
        await db_session.flush()


# --- Two people at the same moment ------------------------------------------
#
# These cannot use db_session. Its whole trick is that everything shares one
# connection, and one connection cannot race itself. So they commit for real,
# on a connection each, and tidy up afterwards.


SessionFactory = Callable[[], AsyncSession]


class SlowIncidents(IncidentRepository):
    """Looks at what is unresolved, then hesitates before acting on it.

    A race that needs lucky timing makes a test that passes for the wrong
    reason most of the time. This leaves the gap open long enough for the other
    person to walk into it, every time, unless something is stopping them.
    """

    async def count(self, **filters: object) -> int:
        seen = await super().count(**filters)
        await asyncio.sleep(0.2)
        return seen


class World:
    """One service and two people, committed where every connection sees them."""

    def __init__(self, new_session: SessionFactory) -> None:
        self.new_session = new_session
        self.service_id = 0
        self.asha_id = 0
        self.ravi_id = 0

    @asynccontextmanager
    async def incidents(self) -> AsyncIterator[tuple[IncidentService, AsyncSession]]:
        async with self.new_session() as session:
            yield (
                IncidentService(
                    SlowIncidents(session), ServiceRepository(session), session
                ),
                session,
            )

    async def open(self, title: str = "Checkout returns 502") -> int:
        async with self.incidents() as (incidents, session):
            asha = await session.get(User, self.asha_id)
            incident = await incidents.open(
                self.service_id,
                IncidentCreate(title=title, severity=IncidentSeverity.CRITICAL),
                asha,
            )
            return incident.id

    async def acknowledge(self, incident_id: int, user_id: int) -> str:
        async with self.incidents() as (incidents, session):
            user = await session.get(User, user_id)
            try:
                await incidents.acknowledge(incident_id, user)
            except ConflictError:
                return "conflict"
            return "taken"

    async def resolve(self, incident_id: int, user_id: int) -> str:
        async with self.incidents() as (incidents, session):
            user = await session.get(User, user_id)
            try:
                await incidents.resolve(incident_id, user, f"Fixed by {user_id}.")
            except ConflictError:
                return "conflict"
            return "resolved"

    async def retire(self) -> str:
        async with self.new_session() as session:
            catalog = ServiceCatalog(
                ServiceRepository(session), SlowIncidents(session), session
            )
            try:
                await catalog.change_status(self.service_id, ServiceStatus.RETIRED)
            except BusinessRuleError:
                return "refused"
            return "retired"

    async def try_to_open(self) -> str:
        try:
            await self.open()
        except BusinessRuleError:
            return "refused"
        return "opened"

    async def service_status(self) -> ServiceStatus:
        async with self.new_session() as session:
            service = await session.get(Service, self.service_id)
            return service.status


@pytest.fixture
async def world(test_database: None) -> AsyncIterator[World]:
    engine = create_async_engine(
        get_settings().sqlalchemy_database_uri, poolclass=NullPool
    )
    world = World(lambda: AsyncSession(bind=engine, expire_on_commit=False))

    async with world.new_session() as session:
        asha, ravi = (
            User(email=f"{name}@race.example.com", full_name=name, password_hash="x")
            for name in ("asha", "ravi")
        )
        service = Service(
            slug="race-api", name="Race", service_type=ServiceType.API, team="Race"
        )
        session.add_all([asha, ravi, service])
        await session.commit()
        world.asha_id, world.ravi_id = asha.id, ravi.id
        world.service_id = service.id

    try:
        yield world
    finally:
        async with world.new_session() as session:
            await session.execute(
                delete(Incident).where(Incident.service_id == world.service_id)
            )
            await session.execute(delete(Service).where(Service.id == world.service_id))
            await session.execute(
                delete(User).where(User.id.in_([world.asha_id, world.ravi_id]))
            )
            await session.commit()
        await engine.dispose()


async def together(*people: Awaitable[str]) -> list[str]:
    """Everyone at once. The timeout turns a deadlock into a failure."""
    return list(await asyncio.wait_for(asyncio.gather(*people), timeout=10))


async def test_only_one_of_two_people_gets_the_incident(world: World) -> None:
    incident_id = await world.open()

    outcomes = await together(
        world.acknowledge(incident_id, world.asha_id),
        world.acknowledge(incident_id, world.ravi_id),
    )

    assert sorted(outcomes) == ["conflict", "taken"]


async def test_two_last_incidents_resolved_together_end_the_outage(
    world: World,
) -> None:
    """THE RACE THE ROW LOCK IS FOR.

    Without it each transaction still sees the other's incident as unresolved,
    both leave the service down, and it stays down with nothing wrong.
    """
    first, second = await world.open("Orders fail"), await world.open("Refunds fail")

    outcomes = await together(
        world.resolve(first, world.asha_id),
        world.resolve(second, world.ravi_id),
    )

    assert outcomes == ["resolved", "resolved"]
    assert await world.service_status() is ServiceStatus.HEALTHY


async def test_two_people_resolving_the_same_incident(world: World) -> None:
    incident_id = await world.open()

    outcomes = await together(
        world.resolve(incident_id, world.asha_id),
        world.resolve(incident_id, world.ravi_id),
    )

    assert sorted(outcomes) == ["conflict", "resolved"]
    assert await world.service_status() is ServiceStatus.HEALTHY


async def test_retiring_a_service_while_somebody_opens_an_incident(
    world: World,
) -> None:
    """Either order is fine. Both succeeding is not: that is a retired service
    with an open incident, which nobody can ever put right."""
    outcomes = await together(world.retire(), world.try_to_open())

    assert sorted(outcomes) in (["opened", "refused"], ["refused", "retired"])


async def test_the_lock_returns_the_service_as_it_is_now(world: World) -> None:
    """Waiting for a lock takes time, and the row can change while you wait.
    Deciding from the copy this session read earlier would make the lock
    pointless: it would guard a decision based on old news."""
    async with world.new_session() as session:
        services = ServiceRepository(session)
        before = await services.get_by_id(world.service_id)
        assert before.status is ServiceStatus.HEALTHY

        await world.open()   # somebody else, on another connection

        now = await services.get_for_update(world.service_id)
        assert now.status is ServiceStatus.DOWN
