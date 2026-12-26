"""API schemas for services.

WHY THREE SCHEMAS AND NOT ONE — the fields differ by DIRECTION:

  ServiceCreate   what a client may SEND to create    (no id, no timestamps)
  ServiceUpdate   what a client may SEND to modify    (everything optional)
  ServiceRead     what the server RETURNS             (id and timestamps included)

Collapse them into one class and you immediately have to make every field
optional, which destroys validation on create: a POST with no `slug` would
sail through. You would also have to accept `id` and `created_at` from the
client, letting them overwrite server-owned data. That is a real
vulnerability class — mass assignment.

Separate schemas mean each direction is validated for what it actually is.
"""

import re
from datetime import datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    TypeAdapter,
    field_validator,
)

from app.models.service import ServiceCriticality, ServiceStatus, ServiceType

#: Lowercase words joined by single hyphens: "checkout-api", "orders-db-2".
_SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

_HTTP_URL = TypeAdapter(HttpUrl)


def _check_url(value: str) -> str:
    """Accept only http(s) addresses, and store exactly what was typed.

    THE SCHEME CHECK IS A SECURITY CONTROL. This value is rendered as a link,
    and `javascript:...` in an href runs in the browser of whoever clicks it.

    HttpUrl does the checking but its normalised form is thrown away: it adds
    a trailing slash, and a field that changes what you typed looks broken.
    """
    _HTTP_URL.validate_python(value)
    return value


WebAddress = Annotated[str, Field(max_length=500), AfterValidator(_check_url)]

#: Trimmed BEFORE the length is checked, so that three spaces are not a name.
#: The name is also what people click on in the list, and there is nothing to
#: click on in a blank one.
Line = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]


class ServiceBase(BaseModel):
    """Fields common to create and update.

    Kept as a base so a new field is added in ONE place. Note it deliberately
    contains no id and no timestamps: those are server-owned.
    """

    name: Line = Field(description="Human-readable name, e.g. 'Checkout API'.")
    service_type: ServiceType = Field(description="What kind of thing this is.")
    team: Line = Field(
        description="Who owns it and gets called about it, e.g. 'Payments'."
    )
    url: WebAddress | None = Field(
        default=None, description="Where it runs, if it has an address."
    )
    criticality: ServiceCriticality = Field(
        default=ServiceCriticality.MEDIUM,
        description="How much it matters when this service is down.",
    )
    notes: str | None = Field(default=None)


class ServiceCreate(ServiceBase):
    """Body of POST /services.

    `slug` appears HERE and not in ServiceBase, and that is deliberate: it is
    set at creation and must not be changed by a plain update. Alerts,
    dashboards and scripts refer to a service by this name, and silently
    renaming it via PATCH would cut every one of them off.
    """

    slug: str = Field(
        min_length=1,
        max_length=50,
        description="Short unique name, e.g. 'checkout-api'.",
        examples=["checkout-api"],
    )

    @field_validator("slug")
    @classmethod
    def normalise_slug(cls, value: str) -> str:
        """Lowercase and trim the slug before it is ever stored.

        NORMALISE AT THE BOUNDARY, ONCE. If we accepted both 'Checkout-API'
        and 'checkout-api', the UNIQUE constraint would happily store both and
        people would see phantom duplicates. Doing it in the schema means
        every entry point — API, importer, admin tool — gets the same
        treatment, because they all construct this object.

        What cannot be fixed by lowercasing is refused rather than guessed at.
        Turning "Checkout API!" into "checkout-api" would be convenient, right
        up to the day an alert arrives for a name nobody remembers choosing.
        """
        slug = value.strip().lower()
        if not _SLUG.match(slug):
            raise ValueError(
                "Use lowercase letters, numbers and single hyphens, "
                "like 'checkout-api'."
            )
        return slug


class ServiceUpdate(BaseModel):
    """Body of PATCH /services/{id}. Every field optional.

    PATCH means PARTIAL update: send only what changes. That is why this does
    not inherit ServiceBase — inheriting would make required fields required
    again, forcing clients to resend the whole object.

    The catch this creates: `None` becomes ambiguous. Does `{"url": null}`
    mean "clear it" or "I did not mention it"? Pydantic answers this with
    `model_dump(exclude_unset=True)`, which reports only the keys the client
    ACTUALLY SENT. The business layer relies on that — see
    ServiceCatalog.update.

    `slug` and `status` are absent on purpose. The slug is identity; status
    changes have their own endpoint, because retiring a service has rules that
    a generic field update must not silently bypass.
    """

    model_config = ConfigDict(extra="forbid")

    name: Line | None = None
    service_type: ServiceType | None = None
    team: Line | None = None
    url: WebAddress | None = None
    criticality: ServiceCriticality | None = None
    notes: str | None = None

    @field_validator("name", "service_type", "team", "criticality")
    @classmethod
    def refuse_null(cls, value: object) -> object:
        """`null` means "clear this", and these four cannot be empty.

        They are optional here only because a client may leave them OUT.
        Pydantic does not validate a default, so this runs exactly when the
        client sent the field. Without it the database refused the null
        instead, and the client saw a 500.
        """
        if value is None:
            raise ValueError("This cannot be cleared.")
        return value


class ServiceRead(BaseModel):
    """What the API returns for a single service.

    `from_attributes=True` lets Pydantic build this from a SQLAlchemy object
    by reading attributes rather than dict keys — so a route can return an
    ORM instance and FastAPI converts it.

    This class is also a SECURITY BOUNDARY. Only what is listed here can ever
    reach a client. Add a column to the model tomorrow and it stays private
    until someone deliberately adds it to this schema. Returning ORM objects
    directly is how password hashes end up in JSON.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    service_type: ServiceType
    status: ServiceStatus
    criticality: ServiceCriticality
    team: str
    url: str | None
    notes: str | None
    created_at: datetime
    updated_at: datetime


class ServiceListItem(ServiceRead):
    """A service as a row in a list, with the one number that matters there.

    Not on ServiceRead, because it costs a query. A list pays for it once, for
    the whole page — see IncidentRepository.unresolved_counts.
    """

    unresolved_incidents: int = Field(
        description="Incidents that are open or acknowledged."
    )


class ServiceStatusUpdate(BaseModel):
    """Body of PATCH /services/{id}/status.

    Status lives on its OWN endpoint rather than in ServiceUpdate, and that is
    a deliberate API-design choice worth understanding.

    Changing status is not editing a field — it is a STATE TRANSITION with
    rules attached: a service with an unresolved critical incident is not
    healthy, whatever anyone clicks. Folding it into a generic PATCH would
    mean every one of those rules has to be re-checked on a request that might
    only be fixing a typo in `notes`.

    Separate endpoints for transitions also make audit logs, permissions and
    rate limits expressible: "who may retire a service?" is a different
    question from "who may correct its team?"
    """

    model_config = ConfigDict(extra="forbid")

    status: ServiceStatus = Field(description="The status to move to.")
    reason: str | None = Field(
        default=None,
        max_length=500,
        description="Why. Recorded in the log.",
    )


class ServicePage(BaseModel):
    """A page of services plus the metadata needed to fetch the next one.

    Returning a bare JSON array is a design mistake you cannot undo without
    a breaking change: there is nowhere to put the total count, and nowhere
    to add a cursor later. Wrap collections in an object from day one.
    """

    items: list[ServiceListItem]
    total: int = Field(description="Total rows matching the filter, ignoring paging.")
    limit: int = Field(description="Page size that was applied.")
    offset: int = Field(description="Rows skipped.")
