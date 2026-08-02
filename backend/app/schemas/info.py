"""Response schema for the service-info endpoint."""

from pydantic import BaseModel, Field


class InfoResponse(BaseModel):
    """Body returned by GET /api/v1/info.

    Deliberately a separate class from HealthResponse even though the two
    share three fields. They are different contracts with different
    audiences and different lifetimes:

      * /health is consumed by machines (load balancers, Kubernetes).
        It must stay tiny and stable forever.
      * /info is consumed by humans and dashboards. It will grow.

    Merging them to "avoid duplication" would couple your uptime probe to
    your debugging dashboard — and every future field added for humans
    would ship to your load balancer too. Duplication is cheaper than the
    wrong abstraction.
    """

    service: str = Field(description="Human-readable service name.")
    version: str = Field(description="Application version, e.g. 0.1.0.")
    environment: str = Field(description="local | test | staging | production.")
    python_version: str = Field(description="Interpreter version running the app.")
    docs_enabled: bool = Field(
        description="Whether the interactive /docs UI is currently served."
    )

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "service": "FieldOps AI",
                    "version": "0.1.0",
                    "environment": "local",
                    "python_version": "3.11.9",
                    "docs_enabled": True,
                }
            ]
        }
    }
