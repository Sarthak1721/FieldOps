"""SQLAlchemy ORM models — the shape of the DATABASE.

EVERY model must be imported here, and this module must be imported by
Alembic's env.py.

Why: a model class only registers itself in `Base.metadata` when its module
is IMPORTED. Alembic generates migrations by diffing `Base.metadata` against
the live database — so a model nobody imported is invisible to Alembic, and
autogenerate will cheerfully produce a migration that DROPS the table it
does not know about.

That failure is silent and destructive. This file is the guard against it.
"""

from app.models.alert import Alert, AlertKey
from app.models.guide import Guide, GuideChunk, GuideStatus
from app.models.incident import Incident, IncidentSeverity, IncidentStatus
from app.models.service import (
    Service,
    ServiceCriticality,
    ServiceStatus,
    ServiceType,
)
from app.models.token import RevokedToken
from app.models.user import User, UserRole

# __all__ documents the public surface of the package and stops linters
# flagging these imports as unused — they exist for their side effect
# (registering the mapping) as much as for re-export.
__all__ = [
    "Alert",
    "AlertKey",
    "Guide",
    "GuideChunk",
    "GuideStatus",
    "Incident",
    "IncidentSeverity",
    "IncidentStatus",
    "RevokedToken",
    "Service",
    "ServiceCriticality",
    "ServiceStatus",
    "ServiceType",
    "User",
    "UserRole",
]
