"""let alerts open incidents

Revision ID: f1c6d82e9a47
Revises: e3a7c91b5d28
Create Date: 2026-12-26 17:40:00.000000+00:00

Until now somebody had to open every incident, so every incident had a person.
One that an alert opens has none. It has a group of alerts instead, and the
alerts get a table of their own.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f1c6d82e9a47"
down_revision: str | None = "e3a7c91b5d28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this migration."""
    op.alter_column("incidents", "opened_by_id", nullable=True)
    op.add_column("incidents", sa.Column("alert_group", sa.String(length=64)))
    op.create_check_constraint(
        "opened_by_person_or_alert",
        "incidents",
        "(opened_by_id IS NULL) <> (alert_group IS NULL)",
    )
    op.create_index(
        "uq_incidents_unresolved_alert_group",
        "incidents",
        ["service_id", "alert_group"],
        unique=True,
        postgresql_where=sa.text("status <> 'resolved'"),
    )

    op.create_table(
        "alerts",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("incident_id", sa.BigInteger(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("labels", postgresql.JSONB(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("source_url", sa.String(length=2000)),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["incidents.id"],
            name="fk_alerts_incident",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alerts")),
    )
    op.create_index(
        "uq_alerts_incident_fingerprint",
        "alerts",
        ["incident_id", "fingerprint"],
        unique=True,
    )


def downgrade() -> None:
    """Revert this migration.

    INCIDENTS THAT AN ALERT OPENED ARE DELETED. The version before this one
    needs somebody who opened it, and there was nobody. Putting a name there
    anyway would be a false entry in the history.
    """
    op.drop_table("alerts")
    op.execute("DELETE FROM incidents WHERE opened_by_id IS NULL")

    op.drop_index("uq_incidents_unresolved_alert_group", table_name="incidents")
    op.drop_constraint(
        op.f("ck_incidents_opened_by_person_or_alert"), "incidents", type_="check"
    )
    op.drop_column("incidents", "alert_group")
    op.alter_column("incidents", "opened_by_id", nullable=False)
