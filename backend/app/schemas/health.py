"""Response schemas for the health endpoints.

A *schema* describes the shape of data crossing the API boundary.
A *model* (coming in Phase 3) describes the shape of data in the database.
They are deliberately separate classes: your table has columns you must
never return (password_hash), and your API has fields no table stores.
"""

from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Body returned by GET /api/v1/health.

    FastAPI uses this class three ways at once:
      1. serialization — converts the returned object to JSON,
      2. filtering — strips any field not declared here,
      3. documentation — generates the OpenAPI schema shown in /docs.
    """

    status: Literal["ok"] = Field(
        default="ok",
        description="Always 'ok'. If you can read this, the process is alive.",
    )
    service: str = Field(description="Human-readable service name.")
    environment: str = Field(description="Which environment answered you.")
    version: str = Field(description="Application version.")

    # `json_schema_extra` injects a worked example into /docs so the
    # generated documentation shows real data, not empty strings.
    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "status": "ok",
                    "service": "FieldOps AI",
                    "environment": "local",
                    "version": "0.1.0",
                }
            ]
        }
    }
