"""Alerts that open incidents: the messages, the rules and the races.

Marked `integration`: these need real Postgres. That a problem gets ONE incident
is a promise of the database and of a lock, and neither can be pretended.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import send_alert
from app.core.exceptions import BusinessRuleError
from app.models.alert import Alert, AlertKey
from app.models.guide import Guide, GuideStatus
from app.models.incident import Incident, IncidentSeverity, IncidentStatus
from app.models.service import ServiceStatus
from app.repositories.alert import AlertRepository
from app.repositories.guide import GuideRepository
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
    open_incident,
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


def message(
    *alerts: dict[str, Any], group: str | None = "pods", **more: object
) -> dict[str, Any]:
    return {"alerts": list(alerts or [alert()]), "groupKey": group, **more}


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

    async def alerts(self, incident_id: int) -> dict[str, Any]:
        response = await self.people.get(f"{INCIDENTS}/{incident_id}/alerts")
        return response.json()

    async def service_status(self) -> str:
        return await status_of(self.people, self.service_id)


async def connect(client: AsyncClient, slug: str = "checkout-api") -> Monitoring:
    service_id = await make_service(client, slug)
    created = await client.post(f"{SERVICES}/{service_id}/alert-key")
    return Monitoring(client, service_id, created.json()["key"])


@pytest.fixture
async def monitoring(lead_client: AsyncClient) -> Monitoring:
    return await connect(lead_client)


AddGuide = Callable[..., Awaitable[int]]


@pytest.fixture
def add_guide(monitoring: Monitoring, db_session: AsyncSession) -> AddGuide:
    """Puts a guide into the database, without a file and without reading it."""

    async def add(
        title: str,
        *,
        service_id: int = monitoring.service_id,
        status: GuideStatus = GuideStatus.READY,
    ) -> int:
        number = await db_session.scalar(select(func.count()).select_from(Guide))
        guide = Guide(
            service_id=service_id,
            title=title,
            original_filename="guide.md",
            stored_filename=f"{number}.md",
            content_hash=f"{number:064}",
            byte_size=1,
            status=status,
            uploaded_by_id=await db_session.scalar(select(AlertKey.created_by_id)),
        )
        db_session.add(guide)
        await db_session.commit()
        return guide.id

    return add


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


# --- When it stops ----------------------------------------------------------


async def test_it_closes_by_itself_if_nobody_has_picked_it_up(
    monitoring: Monitoring,
) -> None:
    opened = await monitoring.send(message(alert(severity="critical")))
    assert await monitoring.service_status() == "down"
    a_minute_ago = datetime.now(timezone.utc) - timedelta(minutes=1)
    over = alert(severity="critical", status="resolved") | {
        "startsAt": (a_minute_ago - timedelta(hours=1)).isoformat(),
        "endsAt": a_minute_ago.isoformat(),
    }

    receipt = await monitoring.send(message(over, status="resolved"))

    assert receipt == {"outcome": "closed", "incident_id": opened["incident_id"]}
    incident = await monitoring.incident(opened["incident_id"])
    assert incident["status"] == "resolved"
    assert incident["resolved_by"] is None
    assert incident["resolution"] == (
        "The alert stopped by itself, before anybody picked it up."
    )
    assert await monitoring.service_status() == "healthy"


async def test_the_end_is_when_the_alert_stopped_not_when_we_heard_of_it(
    monitoring: Monitoring,
) -> None:
    """Alertmanager waits up to five minutes before it says that it is over.
    Nobody wants those in the length of the outage."""
    now = datetime.now(timezone.utc)
    began, ended = now - timedelta(hours=2), now - timedelta(hours=1)
    times = {"startsAt": began.isoformat(), "endsAt": ended.isoformat()}
    opened = await monitoring.send(message(alert() | {"startsAt": times["startsAt"]}))

    await monitoring.send(message(alert(status="resolved") | times, status="resolved"))

    incident = await monitoring.incident(opened["incident_id"])
    for name, moment in (
        ("opened_at", began),
        ("alert_stopped_at", ended),
        ("resolved_at", ended),
    ):
        assert datetime.fromisoformat(incident[name].replace("Z", "+00:00")) == moment


async def test_it_stays_open_for_somebody_who_is_on_it(
    monitoring: Monitoring,
) -> None:
    """They may have restarted something a minute ago, and they are the only one
    who can say what fixed it."""
    opened = await monitoring.send(message(alert(severity="critical")))
    incident_id = opened["incident_id"]
    await monitoring.people.post(f"{INCIDENTS}/{incident_id}/acknowledge")

    receipt = await monitoring.send(message(alert(status="resolved")))

    # The labels differ in the severity, so the first alert is still firing.
    assert receipt["outcome"] == "updated"
    receipt = await monitoring.send(
        message(alert(severity="critical", status="resolved"))
    )
    assert receipt == {"outcome": "stopped", "incident_id": incident_id}
    incident = await monitoring.incident(incident_id)
    assert incident["status"] == "acknowledged"
    assert incident["alert_stopped_at"] is not None
    # Not healthy yet. Whoever is on it says when it is.
    assert await monitoring.service_status() == "down"
    done = await resolve(monitoring.people, incident_id, "Gave it more memory.")
    assert done.json()["resolved_by"]["full_name"] == "Test User"
    assert await monitoring.service_status() == "healthy"


async def test_it_can_start_again_while_somebody_is_on_it(
    monitoring: Monitoring,
) -> None:
    opened = await monitoring.send(message())
    incident_id = opened["incident_id"]
    await monitoring.people.post(f"{INCIDENTS}/{incident_id}/acknowledge")
    await monitoring.send(message(alert(status="resolved")))

    receipt = await monitoring.send(message())

    assert receipt == {"outcome": "updated", "incident_id": incident_id}
    assert (await monitoring.incident(incident_id))["alert_stopped_at"] is None


async def test_it_is_a_new_incident_if_it_starts_again_after_it_closed(
    monitoring: Monitoring,
) -> None:
    first = await monitoring.send(message())
    await monitoring.send(message(alert(status="resolved")))

    second = await monitoring.send(message())

    assert second["outcome"] == "opened"
    assert second["incident_id"] != first["incident_id"]


async def test_it_is_over_when_the_last_one_stops(monitoring: Monitoring) -> None:
    """For a script that reports one thing at a time and knows nothing about
    the others."""

    async def report(site: str, status: str) -> str:
        body = {"alerts": [alert(alertname="SiteDown", site=site, status=status)]}
        return (await monitoring.send(body))["outcome"]

    assert await report("shop", "firing") == "opened"
    assert await report("blog", "firing") == "updated"
    assert await report("shop", "resolved") == "updated"
    assert await report("blog", "resolved") == "closed"


async def test_the_end_of_a_group_is_the_end_of_all_of_it(
    monitoring: Monitoring, db_session: AsyncSession
) -> None:
    """What really happened: pod a stopped first and was mentioned once. The
    last message only spoke of pod b, and pod a would have kept firing here for
    ever if the one in between had been lost."""
    await monitoring.send(message(alert("a"), alert("b"), status="firing"))

    receipt = await monitoring.send(
        message(alert("b", status="resolved"), status="resolved")
    )

    assert receipt["outcome"] == "closed"
    ends = (await db_session.execute(select(Alert.ended_at))).scalars().all()
    assert len(ends) == 2
    assert None not in ends


async def test_a_shortened_message_does_not_speak_for_all(
    monitoring: Monitoring,
) -> None:
    """With `max_alerts`, "resolved" only covers the alerts that are in it."""
    await monitoring.send(message(alert("a"), alert("b"), status="firing"))

    receipt = await monitoring.send(
        message(alert("b", status="resolved"), status="resolved", truncatedAlerts=1)
    )

    assert receipt["outcome"] == "updated"


async def test_somebody_who_comes_too_late_is_told_why(
    monitoring: Monitoring,
) -> None:
    """There is no name to give, and looking for one was an error 500."""
    opened = await monitoring.send(message())
    await monitoring.send(message(alert(status="resolved")))
    url = f"{INCIDENTS}/{opened['incident_id']}"

    resolving = await resolve(monitoring.people, opened["incident_id"])
    taking = await monitoring.people.post(f"{url}/acknowledge")

    assert resolving.status_code == 409
    assert "closed by itself" in resolving.json()["error"]["message"]
    assert taking.status_code == 422


# --- Monitoring that says less than Alertmanager ----------------------------


async def test_a_script_does_not_have_to_repeat_itself(monitoring: Monitoring) -> None:
    """It says that something is wrong, still wrong, and over. When it began and
    what it was are for us to remember."""
    receipt = await monitoring.send({"alerts": [alert()]})
    (before,) = (await monitoring.alerts(receipt["incident_id"]))["alerts"]

    await monitoring.send({"alerts": [alert()]})
    over = {"status": "resolved", "labels": alert()["labels"]}
    assert (await monitoring.send({"alerts": [over]}))["outcome"] == "closed"

    (after,) = (await monitoring.alerts(receipt["incident_id"]))["alerts"]
    assert after["started_at"] == before["started_at"]
    assert after["ended_at"] > before["started_at"]
    assert after["description"] == "Pod is crash looping."


async def test_the_end_of_something_else_is_not_written_down(
    monitoring: Monitoring,
) -> None:
    """Whoever types `--stop` does not repeat every label, and then it looks like
    another alert, one that lasted no time at all."""
    receipt = await monitoring.send(message(alert(severity="critical")))
    over = {"status": "resolved", "labels": {"alertname": "KubePodCrashLooping"}}

    still = await monitoring.send(message(over))
    ended = await monitoring.send(message(over, status="resolved"))

    assert (still["outcome"], ended["outcome"]) == ("updated", "closed")
    found = await monitoring.alerts(receipt["incident_id"])
    assert found["total"] == 1
    assert found["alerts"][0]["labels"]["severity"] == "critical"


async def test_an_alert_that_we_missed_is_written_down(monitoring: Monitoring) -> None:
    """The message about its beginning was lost. Alertmanager says it again."""
    receipt = await monitoring.send(message(alert("a")))
    missed = alert("b", status="resolved") | {
        "startsAt": "2026-01-05T02:00:00Z",
        "endsAt": "2026-01-05T02:10:00Z",
    }

    await monitoring.send(message(alert("a"), missed))

    _, found = (await monitoring.alerts(receipt["incident_id"]))["alerts"]
    assert (found["started_at"], found["ended_at"]) == (
        "2026-01-05T02:00:00Z",
        "2026-01-05T02:10:00Z",
    )


async def test_the_same_thing_can_go_wrong_twice(monitoring: Monitoring) -> None:
    """While something else keeps the incident open."""
    first = await monitoring.send(message(alert("a"), alert("b")))

    async def report(status: str) -> tuple[str, str | None]:
        await monitoring.send(message(alert("a", status=status)))
        found = (await monitoring.alerts(first["incident_id"]))["alerts"]
        (one,) = [one for one in found if one["labels"]["pod"] == "a"]
        return one["started_at"], one["ended_at"]

    began, ended = await report("resolved")
    # Heard twice is not stopped twice.
    assert await report("resolved") == (began, ended)

    began_again, ended_again = await report("firing")
    assert ended_again is None
    assert began < ended < began_again


async def test_one_alert_in_two_incidents_has_two_histories(
    monitoring: Monitoring,
) -> None:
    """Monitoring can send the same alert along two routes, grouped differently."""

    async def times(incident_id: int) -> tuple[str, str | None]:
        (one,) = (await monitoring.alerts(incident_id))["alerts"]
        return one["started_at"], one["ended_at"]

    first = (await monitoring.send(message(alert(), group="a")))["incident_id"]
    second = (await monitoring.send(message(alert(), group="b")))["incident_id"]
    await monitoring.send(message(alert(status="resolved"), group="a"))

    assert (await times(first))[1] is not None
    assert (await times(second))[1] is None
    assert (await times(first))[0] < (await times(second))[0]


# --- What the incident page needs --------------------------------------------


async def test_an_incident_knows_its_alerts(monitoring: Monitoring) -> None:
    """What is still firing is what matters, so that comes first."""

    def at(hour: int) -> dict[str, str]:
        return {"startsAt": f"2026-01-05T{hour:02}:00:00Z"}

    receipt = await monitoring.send(
        message(
            alert("stopped") | at(1),
            alert("second") | at(3),
            alert("first") | at(2) | {"generatorURL": "https://prometheus.example"},
        )
    )
    await monitoring.send(message(alert("stopped", status="resolved") | at(1)))

    found = await monitoring.alerts(receipt["incident_id"])

    assert [one["labels"]["pod"] for one in found["alerts"]] == [
        "first",
        "second",
        "stopped",
    ]
    assert [one["ended_at"] is None for one in found["alerts"]] == [True, True, False]
    assert found["total"] == 3
    first = found["alerts"][0]
    assert first["name"] == "KubePodCrashLooping"
    assert first["description"] == "Pod is crash looping."
    assert first["source_url"] == "https://prometheus.example"
    assert first["started_at"] == "2026-01-05T02:00:00Z"


async def test_no_more_alerts_than_anybody_reads(monitoring: Monitoring) -> None:
    """Message after message with new pods, for as long as it takes to fix."""
    receipt = await monitoring.send(message(*[alert(f"a-{n}") for n in range(70)]))
    await monitoring.send(message(*[alert(f"b-{n}") for n in range(70)]))

    found = await monitoring.alerts(receipt["incident_id"])

    assert len(found["alerts"]) == 100
    assert found["total"] == 140


async def test_the_guide_with_the_name_of_the_alert_is_the_one(
    monitoring: Monitoring, add_guide: AddGuide
) -> None:
    """However it is spelled. A guide that is only similar is what the search is
    for, and what this must not claim to have found."""
    guide = await add_guide("Kube pod crash-looping")
    await add_guide("KubePodCrashLooping on checkout")
    await add_guide("KubePodNotReady")

    receipt = await monitoring.send(REAL_MESSAGE)

    found = await monitoring.alerts(receipt["incident_id"])
    assert found["guides"] == [{"id": guide, "title": "Kube pod crash-looping"}]


async def test_a_guide_that_comes_during_the_outage_counts(
    monitoring: Monitoring, add_guide: AddGuide
) -> None:
    receipt = await monitoring.send(REAL_MESSAGE)
    assert (await monitoring.alerts(receipt["incident_id"]))["guides"] == []

    guide = await add_guide("KubePodCrashLooping")

    found = await monitoring.alerts(receipt["incident_id"])
    assert [one["id"] for one in found["guides"]] == [guide]


async def test_each_alert_gets_its_own_guide(
    monitoring: Monitoring, add_guide: AddGuide
) -> None:
    """What broke first may well be what broke the rest, so that comes first."""
    disk, pods = await add_guide("DiskFull"), await add_guide("KubePodCrashLooping")

    receipt = await monitoring.send(
        message(
            alert("late", alertname="Disk full"),
            alert("early") | {"startsAt": "2026-01-05T02:00:00Z"},
            alert("later", alertname="DiskFull"),
        )
    )

    found = await monitoring.alerts(receipt["incident_id"])
    assert [one["id"] for one in found["guides"]] == [pods, disk]


async def test_of_two_guides_with_the_same_name_the_own_one_wins(
    monitoring: Monitoring, add_guide: AddGuide, lead_client: AsyncClient
) -> None:
    kubernetes = await make_service(lead_client, "kubernetes")
    own = await add_guide("KubePodCrashLooping", service_id=monitoring.service_id)
    # Newer, and that is what decides between two that are both elsewhere.
    await add_guide("KubePodCrashLooping", service_id=kubernetes)

    receipt = await monitoring.send(REAL_MESSAGE)

    found = await monitoring.alerts(receipt["incident_id"])
    assert [one["id"] for one in found["guides"]] == [own]


async def test_a_guide_that_cannot_be_read_is_not_offered(
    monitoring: Monitoring, add_guide: AddGuide, lead_client: AsyncClient
) -> None:
    gone = await make_service(lead_client, "gone")
    await add_guide("KubePodCrashLooping", service_id=gone)
    await add_guide("KubePodCrashLooping", status=GuideStatus.FAILED)
    await lead_client.delete(f"{SERVICES}/{gone}")

    receipt = await monitoring.send(REAL_MESSAGE)

    assert (await monitoring.alerts(receipt["incident_id"]))["guides"] == []


async def test_names_in_other_alphabets_are_not_all_the_same(
    monitoring: Monitoring, add_guide: AddGuide
) -> None:
    """Keeping only a to z would leave "90" of both."""
    guide = await add_guide("डिस्क-90")
    await add_guide("सर्वर 90")

    receipt = await monitoring.send(message(alert(alertname="डिस्क 90")))

    found = await monitoring.alerts(receipt["incident_id"])
    assert [one["id"] for one in found["guides"]] == [guide]


async def test_an_incident_that_a_person_opened_has_no_alerts(
    monitoring: Monitoring,
) -> None:
    await monitoring.send(message())
    incident = await open_incident(monitoring.people, monitoring.service_id)

    found = await monitoring.alerts(incident["id"])

    assert found == {"alerts": [], "total": 0, "guides": []}
    missing = await monitoring.people.get(f"{INCIDENTS}/999999/alerts")
    assert missing.status_code == 404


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


# --- The script that pretends to be one -------------------------------------


async def test_the_demo_script_does_what_it_says(monitoring: Monitoring) -> None:
    async def run(*arguments: str) -> tuple[str, int]:
        body = send_alert.message(send_alert.parse(arguments))
        receipt = await monitoring.send(body)
        assert receipt["outcome"] in send_alert.OUTCOMES
        return receipt["outcome"], receipt["incident_id"]

    outcome, incident_id = await run()

    assert outcome == "opened"
    incident = await monitoring.incident(incident_id)
    assert incident["title"] == "KubePodCrashLooping: Pod is crash looping."
    assert await run("--label", "pod=b") == ("updated", incident_id)
    assert await run("--severity", "critical") == ("updated", incident_id)
    assert await monitoring.service_status() == "down"
    # All three of them, although this only names the first.
    assert await run("--stop") == ("closed", incident_id)
    assert await monitoring.service_status() == "healthy"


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


@pytest.mark.parametrize(
    ("constraint", "values"),
    [
        ("only_alerts_stop", {"alert_stopped_at": datetime.now(timezone.utc)}),
        (
            "resolved_by_person_or_alert",
            {
                "status": IncidentStatus.RESOLVED,
                "resolved_at": datetime.now(timezone.utc),
                "resolution": "It was gone.",
            },
        ),
    ],
)
async def test_only_an_alert_can_end_an_incident_without_a_person(
    monitoring: Monitoring,
    db_session: AsyncSession,
    constraint: str,
    values: dict[str, Any],
) -> None:
    db_session.add(
        Incident(
            service_id=monitoring.service_id,
            title="Broken",
            severity=IncidentSeverity.WARNING,
            opened_by_id=await db_session.scalar(select(AlertKey.created_by_id)),
            **values,
        )
    )

    with pytest.raises(IntegrityError, match=f"ck_incidents_{constraint}"):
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
) -> tuple[str, int]:
    """A message arrives on a connection of its own."""
    async with world.new_session() as session:
        service = AlertService(
            AlertRepository(session),
            SlowLookup(session, has_looked or asyncio.Event()),
            ServiceRepository(session),
            GuideRepository(session),
            session,
        )
        key = AlertKey(service_id=world.service_id)   # only says which service
        receipt = await service.receive(
            key, AlertMessage.model_validate(message(*alerts))
        )
        return receipt.outcome, receipt.incident_id


async def test_two_messages_at_the_same_moment_open_one_incident(
    world: World,
) -> None:
    """THE RACE THE LOCK IS FOR. When the Alertmanagers of a cluster cannot reach
    each other, each of them sends everything: twice is better than not at all."""
    receipts = await together(*(report(world, alert("a")) for _ in range(3)))

    assert sorted(outcome for outcome, _ in receipts) == [
        "opened",
        "updated",
        "updated",
    ]
    assert len({incident_id for _, incident_id in receipts}) == 1


async def test_resolving_an_incident_that_has_just_become_critical(
    world: World,
) -> None:
    """Somebody presses "Resolve" on a warning. In that second an alert makes it
    critical and marks the service down. Going by what the page said, resolving
    it would leave the service down with nothing wrong."""
    _, incident_id = await report(world, alert("a"))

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

    assert outcomes == [("updated", incident_id), "resolved"]
    assert await world.service_status() is ServiceStatus.HEALTHY


@pytest.mark.parametrize("head_start", [0.0, 0.1, 0.3])
async def test_an_alert_stops_while_somebody_picks_it_up(
    world: World, head_start: float
) -> None:
    """Either they have it and it stays open for them, or it is over and they
    are told so. It is never closed under the hands of somebody who has it."""
    _, incident_id = await report(world, alert("a"))

    async def press_acknowledge() -> str:
        await asyncio.sleep(head_start)
        try:
            return await world.acknowledge(incident_id, world.asha_id)
        except BusinessRuleError:
            return "too late"

    (alert_outcome, _), person = await together(
        report(world, alert("a", status="resolved")), press_acknowledge()
    )

    assert (alert_outcome, person) in [("stopped", "taken"), ("closed", "too late")]
