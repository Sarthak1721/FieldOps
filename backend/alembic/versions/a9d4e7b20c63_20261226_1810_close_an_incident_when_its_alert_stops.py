"""close an incident when its alert stops

Revision ID: a9d4e7b20c63
Revises: f1c6d82e9a47
Create Date: 2026-12-26 18:10:00.000000+00:00

An alert that stops before anybody has picked up its incident ends it. Such an
incident is resolved, and by nobody, which the rules did not allow until now.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a9d4e7b20c63"
down_revision: str | None = "f1c6d82e9a47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this migration."""
    op.add_column(
        "incidents", sa.Column("alert_stopped_at", sa.DateTime(timezone=True))
    )
    op.drop_constraint(
        op.f("ck_incidents_resolved_has_details"), "incidents", type_="check"
    )
    op.create_check_constraint(
        "resolved_has_details",
        "incidents",
        "(status = 'resolved') = (resolved_at IS NOT NULL) AND "
        "(status = 'resolved') = (resolution IS NOT NULL) AND "
        "(status = 'resolved' OR resolved_by_id IS NULL)",
    )
    op.create_check_constraint(
        "resolved_by_person_or_alert",
        "incidents",
        "status <> 'resolved' OR resolved_by_id IS NOT NULL "
        "OR alert_stopped_at IS NOT NULL",
    )
    op.create_check_constraint(
        "only_alerts_stop",
        "incidents",
        "alert_stopped_at IS NULL OR alert_group IS NOT NULL",
    )


def downgrade() -> None:
    """Revert this migration.

    INCIDENTS THAT ENDED BY THEMSELVES ARE DELETED, because the version before
    this one needs somebody who resolved them. The others stay.
    """
    op.execute(
        "DELETE FROM incidents WHERE status = 'resolved' AND resolved_by_id IS NULL"
    )
    op.drop_constraint(
        op.f("ck_incidents_only_alerts_stop"), "incidents", type_="check"
    )
    op.drop_constraint(
        op.f("ck_incidents_resolved_by_person_or_alert"), "incidents", type_="check"
    )
    op.drop_constraint(
        op.f("ck_incidents_resolved_has_details"), "incidents", type_="check"
    )
    op.create_check_constraint(
        "resolved_has_details",
        "incidents",
        "(status = 'resolved') = (resolved_at IS NOT NULL) AND "
        "(status = 'resolved') = (resolved_by_id IS NOT NULL) AND "
        "(status = 'resolved') = (resolution IS NOT NULL)",
    )
    op.drop_column("incidents", "alert_stopped_at")
