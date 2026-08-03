"""API schemas for inspections."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.inspection import InspectionResult


class InspectionCreate(BaseModel):
    """Body of POST /assets/{asset_id}/inspections.

    Note what is ABSENT: `asset_id` and `inspector_id`.

    `asset_id` comes from the URL, because the inspection is a sub-resource
    of the asset. Accepting it in the body as well would let a client send a
    body that disagrees with the path, and you would have to decide which
    wins — a question with no good answer.

    `inspector_id` comes from the ACCESS TOKEN. Letting a client name the
    inspector would let any technician file work under a colleague's name.
    Identity is never taken from the request body when the server already
    knows it.
    """

    model_config = ConfigDict(extra="forbid")

    result: InspectionResult = Field(description="Outcome of the inspection.")
    findings: str | None = Field(
        default=None, max_length=5000, description="What was observed."
    )
    performed_at: datetime | None = Field(
        default=None,
        description=(
            "When the work happened. Defaults to now. Supplied by mobile "
            "clients syncing work done offline."
        ),
    )


class InspectorSummary(BaseModel):
    """Just enough about the inspector to render a row.

    NOT UserRead. That schema carries email, role and is_active — none of
    which a technician browsing inspection history needs, and email is
    personal data. Expose the minimum each context actually requires rather
    than reusing whatever schema already exists.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str


class InspectionRead(BaseModel):
    """One inspection, with its inspector embedded."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    asset_id: int
    result: InspectionResult
    findings: str | None
    performed_at: datetime
    created_at: datetime

    # A NESTED OBJECT, which is why the repository must eagerly load the
    # relationship. Serialising this touches `inspection.inspector`, and with
    # lazy="raise" on the model that is an ERROR unless it was loaded up
    # front. The schema and the query are coupled, and deliberately so: the
    # error appears immediately in a test rather than as fifty extra queries
    # nobody notices.
    inspector: InspectorSummary


class InspectionPage(BaseModel):
    """A page of inspections."""

    items: list[InspectionRead]
    total: int
    limit: int
    offset: int


class AssetInspectionSummary(BaseModel):
    """Aggregate inspection state for one asset, for list views.

    THE POINT OF THIS SCHEMA is to make the N+1 problem avoidable. A list of
    50 assets that each render "last inspected / open issues" would otherwise
    walk `asset.inspections` per row — 51 queries. Computing the aggregate in
    ONE grouped query instead is the fix, and this is the shape it returns.
    """

    model_config = ConfigDict(from_attributes=True)

    total_inspections: int
    last_performed_at: datetime | None
    last_result: InspectionResult | None
