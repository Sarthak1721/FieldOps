"""Response schemas for the health endpoints.

A *schema* describes the shape of data crossing the API boundary.
A *model* describes the shape of data in the database.
They are deliberately separate classes: your table has columns you must
never return (password_hash), and your API has fields no table stores.
"""

from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Body returned by GET /api/v1/health — the LIVENESS probe.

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


class DependencyStatus(BaseModel):
    """Health of one external system this service depends on."""

    name: str = Field(description="Which dependency, e.g. 'postgresql'.")
    healthy: bool = Field(description="True if we could reach it just now.")


class ReadinessResponse(BaseModel):
    """Body returned by GET /api/v1/health/ready — the READINESS probe.

    Deliberately reports WHICH dependency is down but never WHY. "postgres
    unreachable" is useful to your ops team; "connection refused to
    10.0.3.44:5432, password authentication failed for user fieldops" is a
    free map of your infrastructure for anyone who can reach the endpoint.
    Details go in the LOGS, not the response body.
    """

    ready: bool = Field(description="True only if every dependency is healthy.")
    dependencies: list[DependencyStatus] = Field(
        description="Per-dependency breakdown."
    )

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "ready": True,
                    "dependencies": [{"name": "postgresql", "healthy": True}],
                }
            ]
        }
    }
