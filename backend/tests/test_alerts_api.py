"""Alerts that open incidents: the messages, the rules and the races.

Marked `integration`: these need real Postgres. That a problem gets ONE incident
is a promise of the database and of a lock, and neither can be pretended.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.alert import Alert, AlertKey
from app.models.incident import Incident, IncidentSeverity
from app.models.service import ServiceStatus
from app.repositories.alert import AlertRepository
from app.repositories.incident import IncidentRepository
from app.repositories.service import ServiceRepository
from app.schemas.alert import AlertMessage
from app.services.alert import AlertService
from tests.conftest import auth_header
from tests.race import World, together
from tests.test_incidents_api import (
    INCIDENTS,
    SERVICES,
    make_service,
    resolve,
    status_of,
)

pytestmark = pytest.mark.integration

ALERTS = "/api/v1/alerts"

#: Recorded from Alertmanager 0.26, unchanged. The nine digits after the second
#: and the year 1 are how it really writes time.
REAL_MESSAGE: dict[str, Any] = {
    "receiver": "fieldops",
    "status": "firing",
    "alerts": [
        {
            "status": "firing",
            "labels": {
                "alertname": "KubePodCrashLooping",
                "container": "app",
                "namespace": "shop",
                "pod": "checkout-7d9f",
                "severity": "critical",
            },
            "annotations": {
                "description": (
                    "Pod shop/checkout-7d9f (app) is in waiting state "
                    '(reason: "CrashLoopBackOff").'
                ),
                "runbook_url": (
                    "https://runbooks.prometheus-operator.dev/runbooks/kubernetes/"
                    "kubepodcrashlooping"
                ),
                "summary": "Pod is crash looping.",
            },
            "startsAt": "2026-12-26T16:49:44.424047237+05:30",
            "endsAt": "0001-01-01T00:00:00Z",
            "generatorURL": "http://prometheus.example:9090/graph?g0.expr=up",
            "fingerprint": "b8bf616c704c7f4a",
        }
    ],
    "groupLabels": {"alertname": "KubePodCrashLooping"},
    "commonLabels": {
        "alertname": "KubePodCrashLooping",
        "container": "app",
        "namespace": "shop",
        "pod": "checkout-7d9f",
        "severity": "critical",
    },
    "commonAnnotations": {"summary": "Pod is crash looping."},
    "externalURL": "http://vm:9093",
    "version": "4",
    "groupKey": '{}:{alertname="KubePodCrashLooping"}',
    "truncatedAlerts": 0,
}


def alert(
    pod: str = "checkout-1", *, status: str = "firing", **labels: str
) -> dict[str, Any]:
    return {
        "status": status,
        "labels": {
            "alertname": "KubePodCrashLooping",
            "severity": "warning",
            "pod": pod,
            **labels,
        },
        "annotations": {"summary": "Pod is crash looping."},
    }


def message(*alerts: dict[str, Any], group: str | None = "pods") -> dict[str, Any]:
    return {"alerts": list(alerts or [alert()]), "groupKey": group}


class Monitoring:
    """A monitoring system that reports on one service, and the people there.

    A header of its own on every message, because the client is signed in as a
    lead, and a key and an access token are not the same thing.
    """

    def __init__(self, people: AsyncClient, service_id: int, key: str) -> None:
        self.people = people
        self.service_id = service_id
        self.key = key

    async def send(self, body: Any) -> dict[str, Any]:
        # Written by json.dumps, which escapes everything. The client's own
        # encoder refuses to send half a character, and that is needed below.
        response = await self.people.post(
            ALERTS,
            content=json.dumps(body),
            headers=auth_header(self.key) | {"Content-Type": "application/json"},
        )
        assert response.status_code == 200, response.text
        return response.json()

    async def incident(self, incident_id: int) -> dict[str, Any]:
        return (await self.people.get(f"{INCIDENTS}/{incident_id}")).json()

    async def service_status(self) -> str:
        return await status_of(self.people, self.service_id)


async def connect(client: AsyncClient, slug: str = "checkout-api") -> Monitoring:
    service_id = await make_service(client, slug)
    created = await client.post(f"{SERVICES}/{service_id}/alert-key")
    return Monitoring(client, service_id, created.json()["key"])


@pytest.fixture
async def monitoring(lead_client: AsyncClient) -> Monitoring:
    return await connect(lead_client)


# --- Opening ----------------------------------------------------------------


async def test_what_alertmanager_really_sends(
    monitoring: Monitoring, db_session: AsyncSession
) -> None:
    receipt = await monitoring.send(REAL_MESSAGE)

    assert receipt["outcome"] == "opened"
    incident = await monitoring.incident(receipt["incident_id"])
    assert incident["title"] == "KubePodCrashLooping: Pod is crash looping."
    assert incident["severity"] == "critical"
    assert incident["status"] == "open"
    # Nobody opened it, and it does not pretend that somebody did.
    assert incident["opened_by"] is None
    # When it began, not when the message arrived.
    opened_at = datetime.fromisoformat(incident["opened_at"].replace("Z", "+00:00"))
    assert opened_at == datetime(2026, 12, 26, 11, 19, 44, 424047, timezone.utc)
    assert await monitoring.service_status() == "down"

    stored = (await db_session.execute(select(Alert))).scalar_one()
    assert stored.name == "KubePodCrashLooping"
    assert stored.labels == {
        "container": "app",
        "namespace": "shop",
        "pod": "checkout-7d9f",
        "severity": "critical",
    }
    assert "CrashLoopBackOff" in stored.description
    assert stored.source_url == "http://prometheus.example:9090/graph?g0.expr=up"
    assert stored.ended_at is None


async def test_the_least_that_a_script_can_send(monitoring: Monitoring) -> None:
    """A home-made monitor should not have to know about Alertmanager."""
    receipt = await monitoring.send(
        {"alerts": [{"status": "firing", "labels": {"alertname": "SiteDown"}}]}
    )

    incident = await monitoring.incident(receipt["incident_id"])
    assert incident["title"] == "SiteDown"
    assert incident["severity"] == "warning"
    assert incident["opened_at"] is not None


async def test_only_a_critical_alert_marks_the_service_down(
    monitoring: Monitoring,
) -> None:
    """Severities are free text, and "page" or "P1" could mean anything."""
    receipt = await monitoring.send(message(alert(severity="P1")))

    incident = await monitoring.incident(receipt["incident_id"])
    assert incident["severity"] == "warning"
    assert await monitoring.service_status() == "healthy"


async def test_people_handle_it_like_any_other(monitoring: Monitoring) -> None:
    receipt = await monitoring.send(message(alert(severity="critical")))
    url = f"{INCIDENTS}/{receipt['incident_id']}"

    taken = await monitoring.people.post(f"{url}/acknowledge")
    done = await resolve(monitoring.people, receipt["incident_id"], "Rolled back.")

    assert taken.json()["acknowledged_by"]["full_name"] == "Test User"
    assert done.json()["resolved_by"]["full_name"] == "Test User"
    assert await monitoring.service_status() == "healthy"


# --- One problem, one incident ----------------------------------------------


async def test_the_same_message_again_changes_nothing(
    monitoring: Monitoring, db_session: AsyncSession
) -> None:
    """After a timeout, every few hours, and from two Alertmanagers of a cluster
    that have lost sight of each other."""
    first = await monitoring.send(REAL_MESSAGE)
    before = await monitoring.incident(first["incident_id"])

    again = [await monitoring.send(REAL_MESSAGE) for _ in range(3)]

    assert [r["outcome"] for r in again] == ["updated"] * 3
    assert {r["incident_id"] for r in again} == {first["incident_id"]}
    assert await monitoring.incident(first["incident_id"]) == before
    assert await db_session.scalar(select(func.count()).select_from(Incident)) == 1
    assert await db_session.scalar(select(func.count()).select_from(Alert)) == 1


async def test_more_pods_with_the_same_problem_join_the_incident(
    monitoring: Monitoring, db_session: AsyncSession
) -> None:
    first = await monitoring.send(message(alert("a")))

    second = await monitoring.send(message(alert("a"), alert("b"), alert("c")))

    assert second == {"outcome": "updated", "incident_id": first["incident_id"]}
    pods = (await db_session.execute(select(Alert.labels["pod"].astext))).scalars()
    assert sorted(pods) == ["a", "b", "c"]


async def test_another_problem_is_another_incident(monitoring: Monitoring) -> None:
    pods = await monitoring.send(message(alert(), group="pods"))
    disks = await monitoring.send(message(alert(), group="disks"))

    assert (pods["outcome"], disks["outcome"]) == ("opened", "opened")
    assert pods["incident_id"] != disks["incident_id"]


async def test_the_same_problem_in_two_services_is_two_incidents(
    lead_client: AsyncClient,
) -> None:
    checkout = await connect(lead_client)
    orders = await connect(lead_client, "orders-db")

    first = await checkout.send(message())
    second = await orders.send(message())

    assert first["incident_id"] != second["incident_id"]
    incident = await orders.incident(second["incident_id"])
    assert incident["service"]["slug"] == "orders-db"


async def test_without_a_group_the_name_decides(monitoring: Monitoring) -> None:
    first = await monitoring.send(message(alert("a"), group=None))
    same = await monitoring.send(message(alert("b"), group=None))
    other = await monitoring.send(message(alert(alertname="SiteDown"), group=None))

    assert same["incident_id"] == first["incident_id"]
    assert other["incident_id"] != first["incident_id"]


async def test_it_is_a_new_incident_if_it_still_fires_after_it_was_resolved(
    monitoring: Monitoring,
) -> None:
    """Somebody wrote down what fixed it, and it did not. An alert that is
    ignored from then on would be the worst thing this could do."""
    first = await monitoring.send(message())
    await resolve(monitoring.people, first["incident_id"])

    second = await monitoring.send(message())

    assert second["outcome"] == "opened"
    assert second["incident_id"] != first["incident_id"]


async def test_a_critical_alert_makes_the_incident_critical(
    monitoring: Monitoring,
) -> None:
    """Otherwise a warning from this morning would hide an outage."""
    first = await monitoring.send(message(alert("a")))
    assert await monitoring.service_status() == "healthy"

    await monitoring.send(message(alert("a"), alert("b", severity="critical")))

    assert (await monitoring.incident(first["incident_id"]))["severity"] == "critical"
    assert await monitoring.service_status() == "down"
    # And it stays critical: that there was an outage does not become untrue.
    await monitoring.send(message(alert("a")))
    assert (await monitoring.incident(first["incident_id"]))["severity"] == "critical"
    await resolve(monitoring.people, first["incident_id"])
    assert await monitoring.service_status() == "healthy"


async def test_the_end_of_something_unknown_is_not_an_incident(
    monitoring: Monitoring, db_session: AsyncSession
) -> None:
    receipt = await monitoring.send(message(alert(status="resolved")))

    assert receipt == {"outcome": "ignored", "incident_id": None}
    assert await db_session.scalar(select(func.count()).select_from(Incident)) == 0


# --- Titles -----------------------------------------------------------------


async def test_a_group_of_different_alerts_names_the_first(
    monitoring: Monitoring,
) -> None:
    receipt = await monitoring.send(
        message(
            alert("a"),
            alert("b"),
            alert(alertname="CPUThrottlingHigh"),
            alert(alertname="KubePodNotReady"),
        )
    )

    title = (await monitoring.incident(receipt["incident_id"]))["title"]
    assert title == "KubePodCrashLooping and 2 other alerts"


# --- Nothing is refused for looking odd -------------------------------------


async def test_an_odd_alert_still_opens_an_incident(
    monitoring: Monitoring, db_session: AsyncSession
) -> None:
    """Whatever is refused here is a problem that nobody hears about. The only
    trace of it is a line in the log of the monitoring system."""
    tomorrow = datetime.now(timezone.utc) + timedelta(days=1)
    odd = {
        "status": "firing",
        # No name, a number, a zero byte and half a character.
        "labels": {"port": 5432, "path": "/a\u0000b", "text": "x\ud835y"},
        "annotations": {"summary": "x" * 400, "description": "y" * 9000},
        "startsAt": tomorrow.isoformat(),
        "generatorURL": "javascript:alert(1)",
        "somethingNew": {"nobody": "knows"},
    }

    receipt = await monitoring.send({"alerts": [odd, odd], "somethingElse": [1]})

    incident = await monitoring.incident(receipt["incident_id"])
    assert incident["title"].startswith("Unnamed alert: xxx")
    assert len(incident["title"]) == 200
    assert datetime.fromisoformat(
        incident["opened_at"].replace("Z", "+00:00")
    ) <= datetime.now(timezone.utc)
    stored = (await db_session.execute(select(Alert))).scalar_one()
    assert stored.labels == {"port": "5432", "path": "/ab", "text": "xy"}
    assert len(stored.description) == 5000
    # This becomes a link. A script is not something to click on.
    assert stored.source_url is None


async def test_a_storm_does_not_fill_the_database(
    monitoring: Monitoring, db_session: AsyncSession
) -> None:
    """And what is still firing is what gets kept."""
    ended = [alert(f"old-{n}", status="resolved") for n in range(300)]
    firing = [alert(f"new-{n}") for n in range(100)]

    receipt = await monitoring.send(message(*ended, *firing))

    assert receipt["outcome"] == "opened"
    kept = (await db_session.execute(select(Alert))).scalars().all()
    assert len(kept) == 100
    assert all(row.ended_at is None for row in kept)


@pytest.mark.parametrize(
    "body", [{}, {"alerts": []}, {"alerts": [{"status": "on fire"}]}, []]
)
async def test_what_is_not_a_message_is_a_422(
    monitoring: Monitoring, body: Any
) -> None:
    response = await monitoring.people.post(
        ALERTS, json=body, headers=auth_header(monitoring.key)
    )

    assert response.status_code == 422


# --- Who may send -----------------------------------------------------------


async def test_only_a_key_gets_in(monitoring: Monitoring) -> None:
    async def status(headers: dict[str, str]) -> int:
        response = await monitoring.people.post(ALERTS, json=message(), headers=headers)
        return response.status_code

    assert await status(auth_header(monitoring.key)) == 200
    assert await status(auth_header("fieldops_wrong")) == 401
    # The lead who created the key is not a monitoring system.
    assert await status({}) == 401
    monitoring.people.headers.pop("Authorization")
    assert await status({}) == 401


async def test_a_key_opens_nothing_else(monitoring: Monitoring) -> None:
    response = await monitoring.people.get(
        INCIDENTS, headers=auth_header(monitoring.key)
    )

    assert response.status_code == 401


@pytest.mark.parametrize("end", ["replaced", "removed", "service deleted"])
async def test_a_key_that_is_gone_stops_working(
    monitoring: Monitoring, end: str
) -> None:
    service = f"{SERVICES}/{monitoring.service_id}"
    if end == "replaced":
        await monitoring.people.post(f"{service}/alert-key")
    elif end == "removed":
        await monitoring.people.delete(f"{service}/alert-key")
    else:
        await monitoring.people.delete(service)

    response = await monitoring.people.post(
        ALERTS, json=message(), headers=auth_header(monitoring.key)
    )

    assert response.status_code == 401


async def test_a_retired_service_takes_no_alerts(monitoring: Monitoring) -> None:
    await monitoring.people.patch(
        f"{SERVICES}/{monitoring.service_id}/status", json={"status": "retired"}
    )

    response = await monitoring.people.post(
        ALERTS, json=message(), headers=auth_header(monitoring.key)
    )

    assert response.status_code == 422
    assert "is retired" in response.json()["error"]["message"]


async def test_the_page_can_tell_that_something_has_arrived(
    monitoring: Monitoring,
) -> None:
    url = f"{SERVICES}/{monitoring.service_id}/alert-key"
    assert (await monitoring.people.get(url)).json()["last_used_at"] is None

    # Even one that leads to nothing: the connection works.
    await monitoring.send(message(alert(status="resolved")))

    assert (await monitoring.people.get(url)).json()["last_used_at"] is not None


# --- What the database itself refuses ---------------------------------------


async def test_two_unresolved_incidents_for_one_problem_cannot_be_saved(
    monitoring: Monitoring, db_session: AsyncSession
) -> None:
    """The lock prevents this. The index is for the day somebody removes it."""

    def incident() -> Incident:
        return Incident(
            service_id=monitoring.service_id,
            title="Broken",
            severity=IncidentSeverity.WARNING,
            alert_group="a" * 64,
        )

    db_session.add(incident())
    await db_session.flush()
    db_session.add(incident())

    with pytest.raises(IntegrityError, match="uq_incidents_unresolved_alert_group"):
        await db_session.flush()


@pytest.mark.parametrize("both", [True, False])
async def test_an_incident_is_opened_by_a_person_or_an_alert(
    monitoring: Monitoring, db_session: AsyncSession, both: bool
) -> None:
    lead_id = await db_session.scalar(select(AlertKey.created_by_id))
    db_session.add(
        Incident(
            service_id=monitoring.service_id,
            title="Broken",
            severity=IncidentSeverity.WARNING,
            opened_by_id=lead_id if both else None,
            alert_group="a" * 64 if both else None,
        )
    )

    with pytest.raises(
        IntegrityError, match="ck_incidents_opened_by_person_or_alert"
    ):
        await db_session.flush()


# --- At the same moment -----------------------------------------------------


class SlowLookup(IncidentRepository):
    """Looks whether there is an incident, then hesitates before acting on it."""

    def __init__(self, session: AsyncSession, has_looked: asyncio.Event) -> None:
        super().__init__(session)
        self._has_looked = has_looked

    async def get_unresolved_by_alert(
        self, service_id: int, alert_group: str
    ) -> Incident | None:
        found = await super().get_unresolved_by_alert(service_id, alert_group)
        self._has_looked.set()
        await asyncio.sleep(0.2)
        return found


async def report(
    world: World, *alerts: dict[str, Any], has_looked: asyncio.Event | None = None
) -> int:
    """A message arrives on a connection of its own. Returns the incident."""
    async with world.new_session() as session:
        service = AlertService(
            AlertRepository(session),
            SlowLookup(session, has_looked or asyncio.Event()),
            ServiceRepository(session),
            session,
        )
        key = AlertKey(service_id=world.service_id)   # only says which service
        receipt = await service.receive(
            key, AlertMessage.model_validate(message(*alerts))
        )
        return receipt.incident_id


async def test_two_messages_at_the_same_moment_open_one_incident(
    world: World,
) -> None:
    """THE RACE THE LOCK IS FOR. When the Alertmanagers of a cluster cannot reach
    each other, each of them sends everything: twice is better than not at all."""
    incidents = await together(*(report(world, alert("a")) for _ in range(3)))

    assert len(set(incidents)) == 1


async def test_resolving_an_incident_that_has_just_become_critical(
    world: World,
) -> None:
    """Somebody presses "Resolve" on a warning. In that second an alert makes it
    critical and marks the service down. Going by what the page said, resolving
    it would leave the service down with nothing wrong."""
    incident_id = await report(world, alert("a"))

    has_looked = asyncio.Event()

    async def press_resolve() -> str:
        await has_looked.wait()   # now the alert is being processed
        return await world.resolve(incident_id, world.asha_id)

    outcomes = await together(
        report(
            world,
            alert("a"),
            alert("b", severity="critical"),
            has_looked=has_looked,
        ),
        press_resolve(),
    )

    assert outcomes == [incident_id, "resolved"]
    assert await world.service_status() is ServiceStatus.HEALTHY
