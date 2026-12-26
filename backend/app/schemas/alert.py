"""API schemas for alerts."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

from app.schemas.incident import PersonSummary


def _unless_unknown(moment: datetime) -> datetime | None:
    """Go has no null for a time, so programs written in it send the year 1."""
    return None if moment.year == 1 else moment


Moment = Annotated[AwareDatetime, AfterValidator(_unless_unknown)]


class ReceivedAlert(BaseModel):
    """One alert, the way Prometheus Alertmanager describes it.

    AS LITTLE AS POSSIBLE IS REQUIRED, and what is unknown is ignored instead
    of refused. That is the opposite of every other schema in this project, and
    on purpose. A refused form goes back to somebody who can correct it. A
    refused alert is a problem that nobody hears about.
    """

    model_config = ConfigDict(
        extra="ignore", populate_by_name=True, coerce_numbers_to_str=True
    )

    status: Literal["firing", "resolved"]
    labels: dict[str, str] = Field(
        default_factory=dict,
        description="What the alert is called and what it is about.",
        examples=[
            {
                "alertname": "KubePodCrashLooping",
                "severity": "warning",
                "namespace": "shop",
                "pod": "checkout-7d9f",
            }
        ],
    )
    annotations: dict[str, str] = Field(
        default_factory=dict,
        description="Text for people: `summary` and `description`.",
        examples=[{"summary": "Pod is crash looping."}],
    )
    starts_at: Moment | None = Field(default=None, alias="startsAt")
    ends_at: Moment | None = Field(default=None, alias="endsAt")
    source_url: str | None = Field(default=None, alias="generatorURL")


class AlertMessage(BaseModel):
    """Body of POST /alerts: the webhook format of Prometheus Alertmanager.

    Grafana sends the same fields. So can a script: `alerts` is all it needs.
    """

    model_config = ConfigDict(extra="ignore")

    alerts: list[ReceivedAlert] = Field(min_length=1)

    # Spelled the way it arrives. An alias would be prettier, and on the outer
    # model of a request it makes this version of FastAPI print a warning.
    groupKey: str | None = Field(  # noqa: N815
        default=None,
        description=(
            "Messages with the same one are about the same incident. Without "
            "it, the name of the first alert is used."
        ),
    )

    # About ALL of them, also the ones that this message does not mention.
    status: Literal["firing", "resolved"] | None = None
    truncatedAlerts: int = Field(  # noqa: N815
        default=0, description="How many alerts were left out of this message."
    )


class AlertReceipt(BaseModel):
    """What a message has led to. For whoever tries it by hand."""

    outcome: Literal["opened", "updated", "stopped", "closed", "ignored"] = Field(
        description=(
            "`stopped`: nothing is firing any more, and somebody is working on "
            "it, so the incident stays open. `closed`: nobody was, so it is over."
        )
    )
    incident_id: int | None


class AlertRead(BaseModel):
    """One of the alerts behind an incident."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    labels: dict[str, str] = Field(description="What exactly is affected.")
    source_url: str | None
    started_at: datetime
    ended_at: datetime | None = Field(description="Null while it is firing.")


class GuideName(BaseModel):
    """Enough of a guide to link to it."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str


class IncidentAlerts(BaseModel):
    """The alerts behind an incident, and the guides that are named after them."""

    alerts: list[AlertRead] = Field(
        description="What is still firing first. No more than 100."
    )
    total: int = Field(description="How many there are, also beyond the 100.")
    guides: list[GuideName] = Field(
        description="In the order of the alerts, so the first one comes first."
    )


class AlertKeyRead(BaseModel):
    """The key of a service, WITHOUT the key.

    The database only has a hash of it, so there is nothing to leak here even
    by mistake.
    """

    model_config = ConfigDict(from_attributes=True)

    created_at: datetime
    created_by: PersonSummary
    last_used_at: datetime | None = Field(
        description="When a message last arrived with it. Null: never."
    )


class AlertKeyCreated(AlertKeyRead):
    """The one response that contains the key itself."""

    key: str = Field(description="Shown once. Nobody can look it up later.")
