"""API schemas for assets.

WHY THREE SCHEMAS AND NOT ONE — the fields differ by DIRECTION:

  AssetCreate   what a client may SEND to create      (no id, no timestamps)
  AssetUpdate   what a client may SEND to modify      (everything optional)
  AssetRead     what the server RETURNS               (id and timestamps included)

Collapse them into one class and you immediately have to make every field
optional, which destroys validation on create: a POST with no `tag` would
sail through. You would also have to accept `id` and `created_at` from the
client, letting them overwrite server-owned data. That is a real
vulnerability class — mass assignment.

Separate schemas mean each direction is validated for what it actually is.
"""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.asset import AssetCriticality, AssetStatus, AssetType


class AssetBase(BaseModel):
    """Fields common to create and update.

    Kept as a base so a new field is added in ONE place. Note it deliberately
    contains no id and no timestamps: those are server-owned.
    """

    name: str = Field(
        min_length=1,
        max_length=200,
        description="Human-readable name, e.g. 'Feed Pump A'.",
    )
    asset_type: AssetType = Field(description="What kind of equipment this is.")
    location: str = Field(
        min_length=1,
        max_length=200,
        description="Where it is, e.g. 'Building 4 / Pump House'.",
    )
    manufacturer: str | None = Field(default=None, max_length=120)
    model_number: str | None = Field(default=None, max_length=120)
    serial_number: str | None = Field(default=None, max_length=120)
    installed_on: date | None = Field(
        default=None, description="Commissioning date, if known."
    )
    criticality: AssetCriticality = Field(
        default=AssetCriticality.MEDIUM,
        description="Business impact if this asset fails.",
    )
    notes: str | None = Field(default=None)


class AssetCreate(AssetBase):
    """Body of POST /assets.

    `tag` appears HERE and not in AssetBase, and that is deliberate: a tag
    can be set at creation but must not be changed by a plain update. It is
    the identifier printed on the physical equipment; silently renaming it
    via PATCH would desynchronise the database from the real world.
    """

    tag: str = Field(
        min_length=1,
        max_length=50,
        description="Identifier stencilled on the equipment, e.g. 'PUMP-014'.",
        examples=["PUMP-014"],
    )

    @field_validator("tag")
    @classmethod
    def normalise_tag(cls, value: str) -> str:
        """Uppercase and trim the tag before it is ever stored.

        NORMALISE AT THE BOUNDARY, ONCE. If we accepted both 'pump-014' and
        'PUMP-014', the UNIQUE constraint would happily store both and users
        would see phantom duplicates. Doing it in the schema means every
        entry point — API, importer, admin tool — gets the same treatment,
        because they all construct this object.
        """
        return value.strip().upper()

    @field_validator("name", "location")
    @classmethod
    def strip_whitespace(cls, value: str) -> str:
        return value.strip()


class AssetUpdate(BaseModel):
    """Body of PATCH /assets/{id}. Every field optional.

    PATCH means PARTIAL update: send only what changes. That is why this does
    not inherit AssetBase — inheriting would make required fields required
    again, forcing clients to resend the whole object.

    The catch this creates: `None` becomes ambiguous. Does
    `{"manufacturer": null}` mean "clear it" or "I did not mention it"?
    Pydantic answers this with `model_dump(exclude_unset=True)`, which
    reports only the keys the client ACTUALLY SENT. The service relies on
    that — see AssetService.update.

    `tag` and `status` are absent on purpose. Tag is physical identity;
    status changes belong in their own endpoint, because moving an asset to
    DECOMMISSIONED will later trigger business rules that a generic field
    update must not silently bypass.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    asset_type: AssetType | None = None
    location: str | None = Field(default=None, min_length=1, max_length=200)
    manufacturer: str | None = Field(default=None, max_length=120)
    model_number: str | None = Field(default=None, max_length=120)
    serial_number: str | None = Field(default=None, max_length=120)
    installed_on: date | None = None
    criticality: AssetCriticality | None = None
    notes: str | None = None


class AssetRead(BaseModel):
    """What the API returns for a single asset.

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
    tag: str
    name: str
    asset_type: AssetType
    status: AssetStatus
    criticality: AssetCriticality
    location: str
    manufacturer: str | None
    model_number: str | None
    serial_number: str | None
    installed_on: date | None
    notes: str | None
    created_at: datetime
    updated_at: datetime


class AssetStatusUpdate(BaseModel):
    """Body of PATCH /assets/{id}/status.

    Status lives on its OWN endpoint rather than in AssetUpdate, and that is a
    deliberate API-design choice worth understanding.

    Changing status is not editing a field — it is a STATE TRANSITION with
    rules attached, and later with side effects (notifying a supervisor,
    closing open work orders, stopping the maintenance clock). Folding it into
    a generic PATCH would mean every one of those side effects has to be
    re-checked on a request that might only be fixing a typo in `notes`.

    Separate endpoints for transitions also make audit logs, permissions and
    rate limits expressible: "who may decommission an asset?" is a different
    question from "who may correct its location?"
    """

    model_config = ConfigDict(extra="forbid")

    status: AssetStatus = Field(description="The status to move to.")
    reason: str | None = Field(
        default=None,
        max_length=500,
        description="Why. Recorded in the log; required by policy for "
        "decommissioning in a real deployment.",
    )


class AssetPage(BaseModel):
    """A page of assets plus the metadata needed to fetch the next one.

    Returning a bare JSON array is a design mistake you cannot undo without
    a breaking change: there is nowhere to put the total count, and nowhere
    to add a cursor later. Wrap collections in an object from day one.
    """

    items: list[AssetRead]
    total: int = Field(description="Total rows matching the filter, ignoring paging.")
    limit: int = Field(description="Page size that was applied.")
    offset: int = Field(description="Rows skipped.")
