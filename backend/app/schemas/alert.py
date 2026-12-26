"""API schemas for alerts."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.incident import PersonSummary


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
