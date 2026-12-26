"""Alerts from monitoring systems, and the keys that let them in."""

import hashlib
import json
import logging
import secrets
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (
    AuthenticationError,
    BusinessRuleError,
    NotFoundError,
)
from app.core.security import hash_key
from app.core.text import storable
from app.models.alert import Alert, AlertKey
from app.models.guide import Guide
from app.models.incident import Incident, IncidentSeverity
from app.models.service import Service, ServiceStatus
from app.models.user import User
from app.repositories.alert import AlertRepository, Times
from app.repositories.guide import GuideRepository
from app.repositories.incident import IncidentRepository
from app.repositories.service import ServiceRepository
from app.schemas.alert import AlertMessage, AlertReceipt, ReceivedAlert
from app.services import outage

logger = logging.getLogger(__name__)

#: Says what it is, wherever it turns up: in a configuration file, in a log, or
#: in a commit where it should not be. The secret scan in CI looks for it.
KEY_PREFIX = "fieldops_"

#: How many alerts of one message are stored, and how many of one incident are
#: shown. A thousand broken pods are the same problem as a hundred, and nobody
#: reads the list that far.
MAX_ALERTS = 100

#: What stands where a person would have written what fixed it.
CLOSED_BY_ITSELF = "The alert stopped by itself, before anybody picked it up."


class AlertService:
    """Turns messages from a monitoring system into incidents.

    A MESSAGE IS NOT AN EVENT. Alertmanager never says "this is new". It says
    how things are, over and over:

        10:00   crash looping: pod a           there is no incident, open one
        10:05   crash looping: pod a, pod b    there is one. It has two pods now
        14:05   crash looping: pod a, pod b    a reminder. Nothing is different
        14:20   it is over                     close it, unless somebody has it

    So nothing is ever added up here. Every message is compared with what is
    known, and a message that arrives twice changes nothing the second time.
    That is not a detail: Alertmanager sends one again whenever it gets no
    answer, and a cluster of them would rather say something twice than not at
    all.

    AN ALERT CAN CLOSE AN INCIDENT, BUT NOT TAKE IT AWAY FROM ANYBODY. If it
    stops before somebody has looked, there is nothing left to do and nobody to
    ask. If somebody is on it, they are the one who knows why it stopped, and
    that is worth more than a tidy list.

    NO ALERT IS REFUSED BECAUSE IT LOOKS ODD. It would look just as odd every
    time it is sent again, so nobody would ever hear about the problem. A missing
    name, a title that is too long or a clock that is wrong are put right as well
    as possible instead.
    """

    def __init__(
        self,
        repository: AlertRepository,
        incident_repository: IncidentRepository,
        service_repository: ServiceRepository,
        guide_repository: GuideRepository,
        session: AsyncSession,
    ) -> None:
        self._repository = repository
        self._incidents = incident_repository
        self._services = service_repository
        self._guides = guide_repository
        self._session = session

    # --- Messages -----------------------------------------------------------

    async def identify(self, key: str) -> AlertKey:
        """The key that this is, or an error if it is none."""
        found = await self._repository.find_key(hash_key(key))
        if found is None:
            # Without the key. A wrong one here is probably the right one for
            # something else.
            logger.warning("Refused an alert that came with an unknown key")
            raise AuthenticationError()
        return found

    async def receive(self, key: AlertKey, message: AlertMessage) -> AlertReceipt:
        """Open an incident, or bring the one that is there up to date."""
        # LOCK FIRST, like everything that changes an incident and its service.
        # Two messages about the same problem would otherwise both look, both
        # find no incident, and both open one.
        service = await self._services.get_for_update(key.service_id)
        if service is None:
            # Deleted. Its key is still there, but an incident on something that
            # nobody can see is an incident that nobody can close.
            raise AuthenticationError()
        if service.status is ServiceStatus.RETIRED:
            raise BusinessRuleError(
                f"'{service.slug}' is retired, so nothing can be wrong with it."
            )

        now = datetime.now(timezone.utc)
        key.last_used_at = now

        firing = [alert for alert in message.alerts if alert.status == "firing"]
        group = _digest(message.groupKey or _name(message.alerts[0]))
        incident = await self._incidents.get_unresolved_by_alert(service.id, group)

        if incident is not None:
            outcome = "updated"
        elif firing:
            outcome = "opened"
            incident = await self._open(service, group, firing, now)
        else:
            # The end of something that is already resolved, or that began
            # before anybody connected this.
            await self._session.commit()
            return AlertReceipt(outcome="ignored", incident_id=None)

        if any(map(_is_critical, firing)):
            # New, or a warning until now that got worse. Never the other way
            # round: that the critical alert has stopped does not undo that
            # there was one.
            incident.severity = IncidentSeverity.CRITICAL
            outage.begin(service, incident.title)

        alerts = _by_fingerprint(message.alerts)
        known = await self._repository.times(incident.id, alerts)
        await self._repository.save(
            incident.id,
            [
                {"fingerprint": fingerprint} | _row(alert, known.get(fingerprint), now)
                for fingerprint, alert in alerts.items()
                # "It is over", about something that nobody has mentioned before
                # and without saying when it began, is nothing to write down.
                if alert.status == "firing" or alert.starts_at or fingerprint in known
            ],
        )
        if message.status == "resolved" and not message.truncatedAlerts:
            # ALL OF THEM, not only the ones in this message. An alert that
            # stopped is mentioned once. If that one message was lost, it would
            # keep firing here for ever.
            await self._repository.end_all(incident.id, at=now)

        stopped_at = await self._repository.stopped_at(incident.id)
        incident.alert_stopped_at = stopped_at
        # NOW, and not with the commit. Closing is a statement of its own, and the
        # database only lets an incident end without a person if it already knows
        # that the alert has stopped.
        await self._incidents.flush()
        if stopped_at is not None:
            outcome = await self._stopped(service, incident, stopped_at)

        await self._session.commit()
        logger.info(
            "Alert for service=%s: incident id=%s %s, %s firing",
            service.slug,
            incident.id,
            outcome,
            len(firing),
        )
        return AlertReceipt(outcome=outcome, incident_id=incident.id)

    async def _open(
        self,
        service: Service,
        group: str,
        firing: Sequence[ReceivedAlert],
        now: datetime,
    ) -> Incident:
        incident = self._incidents.add(
            Incident(
                service_id=service.id,
                title=_title(firing),
                severity=IncidentSeverity.WARNING,
                # When it BEGAN to fire, and not when we heard of it. Alertmanager
                # waits half a minute for more of the same before it says
                # anything, and much longer if it could not reach us.
                opened_at=min(_began(alert, now) for alert in firing),
                alert_group=group,
            )
        )
        await self._incidents.flush()   # gives it the id that the alerts need
        return incident

    async def _stopped(
        self, service: Service, incident: Incident, at: datetime
    ) -> str:
        """Nothing is firing any more."""
        closed = await self._incidents.close_unless_taken(
            incident.id, at=max(at, incident.opened_at), resolution=CLOSED_BY_ITSELF
        )
        if not closed:
            return "stopped"
        if incident.severity is IncidentSeverity.CRITICAL:
            await outage.end_if_over(service, self._incidents)
        return "closed"

    # --- Reading ------------------------------------------------------------

    async def for_incident(
        self, incident_id: int
    ) -> tuple[Sequence[Alert], int, Sequence[Guide]]:
        """The alerts of an incident, how many there are, and their guides.

        THE GUIDES ARE LOOKED UP NOW, and not when the alert arrived. Half an
        hour into an outage somebody writes the one that was missing, and that
        is when everybody needs to find it.
        """
        incident = await self._incidents.get_by_id(incident_id)
        if incident is None:
            raise NotFoundError("Incident", incident_id)

        alerts = await self._repository.list_for_incident(
            incident_id, limit=MAX_ALERTS
        )
        total = await self._repository.count_for_incident(incident_id)
        names = list(dict.fromkeys(alert.name for alert in alerts))
        named = await self._guides.find_by_name(
            names, service_id=incident.service_id
        )
        # In the order of the alerts, and each only once: "Disk full" and
        # "DiskFull" are two names for the same guide.
        guides = list(dict.fromkeys(named[name] for name in names if name in named))
        return alerts, total, guides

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


# --- From their words to ours -----------------------------------------------


def _name(alert: ReceivedAlert) -> str:
    return _short(alert.labels.get("alertname", ""), 200) or "Unnamed alert"


def _is_critical(alert: ReceivedAlert) -> bool:
    """Only if it says exactly that.

    There is no list of allowed severities, and people write "page", "major" or
    "P1". A critical incident marks its service as down, and a word that nobody
    here knows is no reason to.
    """
    return alert.labels.get("severity", "").strip().lower() == "critical"


def _began(alert: ReceivedAlert, now: datetime) -> datetime:
    """Never in the future, or the incident would have lasted less than nothing."""
    return min(alert.starts_at or now, now)


def _title(firing: Sequence[ReceivedAlert]) -> str:
    """"KubePodCrashLooping: Pod is crash looping."

    THE NAME IS FIRST AND EXACTLY AS IT IS, because the guide has the same one.
    Somebody who asks the guides about this incident searches for its title.
    """
    names = list(dict.fromkeys(map(_name, firing)))
    if len(names) > 1:
        others = len(names) - 1
        return _short(
            f"{names[0]} and {others} other alert{'' if others == 1 else 's'}", 200
        )

    summaries = (alert.annotations.get("summary", "") for alert in firing)
    summary = next(filter(None, map(str.strip, summaries)), "")
    return _short(f"{names[0]}: {summary}" if summary else names[0], 200)


def _by_fingerprint(alerts: Sequence[ReceivedAlert]) -> dict[str, ReceivedAlert]:
    """Each alert once, and no more of them than we keep.

    What is still firing goes first, so that is what is left if there are too many.
    """
    found: dict[str, ReceivedAlert] = {}
    for alert in sorted(alerts, key=lambda alert: alert.status != "firing"):
        found.setdefault(_digest(json.dumps(_labels(alert), sort_keys=True)), alert)
    return dict(list(found.items())[:MAX_ALERTS])


def _labels(alert: ReceivedAlert) -> dict[str, str]:
    return {storable(label): storable(value) for label, value in alert.labels.items()}


def _row(alert: ReceivedAlert, known: Times | None, now: datetime) -> dict[str, Any]:
    about = alert.annotations
    began, ended = _times(alert, known, now)
    return {
        "name": _name(alert),
        "labels": {k: v for k, v in _labels(alert).items() if k != "alertname"},
        "description": _short(
            about.get("description") or about.get("summary") or "", 5000
        )
        or None,
        "source_url": _web_address(alert.source_url),
        "started_at": began,
        "ended_at": ended,
    }


def _times(
    alert: ReceivedAlert, known: Times | None, now: datetime
) -> tuple[datetime, datetime | None]:
    """When an alert began, and when it ended.

    ALERTMANAGER SAYS BOTH, EVERY TIME. A script of somebody's own only says that
    something is wrong, and later that it is not. Then it began when we first heard
    of it, and that is the time to keep.
    """
    is_firing = alert.status == "firing"
    # Known, ended and firing is the same thing going wrong a second time.
    is_same = known is not None and (known.ended_at is None or not is_firing)

    began = min(alert.starts_at or (known.started_at if is_same else now), now)
    if is_firing:
        return began, None
    ended = alert.ends_at or (known.ended_at if is_same else None) or now
    return began, max(began, min(ended, now))


def _web_address(url: str | None) -> str | None:
    """Only http and https. This becomes a link that people click, and a link
    can also be a script."""
    if url is None or not url.lower().startswith(("http://", "https://")):
        return None
    return storable(url) if len(url) <= 2000 else None


def _short(text: str, length: int) -> str:
    text = storable(text).strip()
    return text if len(text) <= length else text[: length - 1].rstrip() + "…"


def _digest(text: str) -> str:
    """Always 64 characters, whatever goes in."""
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()
