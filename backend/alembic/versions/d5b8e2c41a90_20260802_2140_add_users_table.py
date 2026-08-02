"""add users table

Revision ID: d5b8e2c41a90
Revises: c3f7a91d5e42
Create Date: 2026-08-02 21:40:00.000000+00:00

Hand-written for the same reason as the last one: it creates a PARTIAL unique
index, which autogenerate does not reliably detect.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d5b8e2c41a90"
down_revision: str | None = "c3f7a91d5e42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this migration."""
    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), nullable=False),
        # 320 is the RFC 5321 maximum for an email address: 64 for the local
        # part, 1 for the @, 255 for the domain.
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        # 128, though bcrypt output is exactly 60. The headroom means moving
        # to argon2 later needs no migration on this column.
        sa.Column("password_hash", sa.String(length=128), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                "technician",
                "supervisor",
                "admin",
                name="user_role",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="technician",
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
    )

    # Unique email, scoped to ACTIVE accounts — the same partial-index pattern
    # as assets.tag. A deactivated account therefore does not permanently burn
    # its email address, which matters when someone leaves and later returns.
    op.create_index(
        "uq_users_email_active",
        "users",
        ["email"],
        unique=True,
        postgresql_where=sa.text("is_active"),
    )

    # Every login attempt — including every FAILED one — looks a user up by
    # email. Without this index that path is a sequential scan, which is both
    # slow and a convenient way for an attacker to burn your database CPU.
    op.create_index("ix_users_email", "users", ["email"])


def downgrade() -> None:
    """Revert this migration.

    IRREVERSIBLE IN THE ONLY WAY THAT MATTERS: dropping this table destroys
    every account and every password hash. There is no way back short of a
    backup restore. Stated plainly rather than left for someone to discover.
    """
    op.drop_index("ix_users_email", table_name="users")
    op.drop_index("uq_users_email_active", table_name="users")
    op.drop_table("users")
