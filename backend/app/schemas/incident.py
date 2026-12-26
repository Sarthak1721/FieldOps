"""API schemas for incidents."""

from datetime import datetime
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from app.models.incident import IncidentSeverity, IncidentStatus
from app.models.service import ServiceStatus

#: Trimmed BEFORE the length is checked, so a row of spaces is not a title.
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)
]
Resolution = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=5000)
]


class IncidentCreate(BaseModel):
    """Body of POST /services/{service_id}/incidents.

    Note what is ABSENT: `service_id`, `opened_by_id` and `status`.

    `service_id` comes from the URL, because the incident is a sub-resource of
    the service. Accepting it in the body as well would let a client send a
    body that disagrees with the path, and you would have to decide which wins
    — a question with no good answer.

    `opened_by_id` comes from the ACCESS TOKEN. Identity is never taken from
    the request body when the server already knows it.

    `status` always starts at open. The way to change it is to do the thing
    that changes it: acknowledge, or resolve.
    """

    model_config = ConfigDict(extra="forbid")

    title: Title = Field(
        description="What is wrong, in one line.",
        examples=["Checkout returns 502 for every order"],
    )
    severity: IncidentSeverity = Field(
        description="critical marks the service as down; warning does not."
    )
    description: str | None = Field(
        default=None,
        max_length=5000,
        description="What was seen: error messages, what changed, who reported it.",
    )
    # AWARE, so a time without a zone is refused here. "09:30" from a phone in
    # Pune and "09:30" on a server in UTC are five and a half hours apart, and
    # guessing which one was meant puts a false start time in the history.
    opened_at: AwareDatetime | None = Field(
        default=None,
        description=(
            "When it started, with a time zone. Defaults to now. Set it when "
            "writing up something that began earlier."
        ),
    )


class IncidentResolve(BaseModel):
    """Body of POST /incidents/{id}/resolve."""

    model_config = ConfigDict(extra="forbid")

    resolution: Resolution = Field(
        description="What fixed it. Required: it is what the next person needs.",
        examples=["Rolled back deploy 4182, which had the wrong database host."],
    )


class PersonSummary(BaseModel):
    """Just enough about somebody to say who it was.

    NOT UserRead. That schema carries email, role and is_active — none of
    which someone reading an incident needs, and email is personal data.
    Expose the minimum each context actually requires rather than reusing
    whatever schema already exists.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str


class ServiceSummary(BaseModel):
    """The affected service, as much of it as an incident needs to show.

    With its status, because resolving an incident can change it and the
    screen should not have to ask again to find out.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    status: ServiceStatus


class IncidentRead(BaseModel):
    """One incident, with its service and the people involved embedded."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    description: str | None
    severity: IncidentSeverity
    status: IncidentStatus

    # NESTED OBJECTS, which is why the repository must eagerly load these
    # relationships. Serialising this touches `incident.service`, and with
    # lazy="raise" on the model that is an ERROR unless it was loaded up
    # front. The schema and the query are coupled, and deliberately so: the
    # error appears immediately in a test rather than as fifty extra queries
    # nobody notices.
    service: ServiceSummary

    opened_at: datetime
    opened_by: PersonSummary | None = Field(description="Null if an alert opened it.")
    alert_stopped_at: datetime | None = Field(
        description="When its alerts stopped. Null while one is firing."
    )
    acknowledged_at: datetime | None
    acknowledged_by: PersonSummary | None
    resolved_at: datetime | None
    resolved_by: PersonSummary | None = Field(
        description="Null if it closed by itself, because the alert stopped."
    )
    resolution: str | None

    created_at: datetime


class IncidentPage(BaseModel):
    """A page of incidents."""

    items: list[IncidentRead]
    total: int
    limit: int
    offset: int
