"""give services a key for alerts

Revision ID: e3a7c91b5d28
Revises: d2f6b8a1c073
Create Date: 2026-12-26 17:20:00.000000+00:00

A monitoring system cannot sign in like a person, so it gets a key instead. One
for each service, stored as a hash.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e3a7c91b5d28"
down_revision: str | None = "d2f6b8a1c073"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this migration."""
    op.create_table(
        "alert_keys",
        sa.Column("service_id", sa.BigInteger(), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by_id", sa.BigInteger(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["service_id"],
            ["services.id"],
            name="fk_alert_keys_service",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name="fk_alert_keys_created_by",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("service_id", name=op.f("pk_alert_keys")),
    )
    op.create_index("uq_alert_keys_key_hash", "alert_keys", ["key_hash"], unique=True)
    op.create_index(
        op.f("ix_alert_keys_created_by_id"), "alert_keys", ["created_by_id"]
    )


def downgrade() -> None:
    """Revert this migration. Whatever used a key has to be given a new one."""
    op.drop_table("alert_keys")
