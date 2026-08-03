"""add token revocation

Revision ID: e7c2f04b8a13
Revises: d5b8e2c41a90
Create Date: 2026-08-02 22:30:00.000000+00:00

Adds the two mechanisms that make "log out" mean something for a stateless
token: a per-user token_version, and a denylist keyed on jti.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7c2f04b8a13"
down_revision: str | None = "d5b8e2c41a90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this migration."""
    # NOT NULL with a server_default, which is the safe shape for adding a
    # required column to a table that already has rows.
    #
    # Postgres 11+ handles this without rewriting the table, because the
    # default is a CONSTANT — it records the default in the catalogue and
    # materialises it lazily. A VOLATILE default (now(), random(), a
    # sequence) would rewrite every row and take a long exclusive lock. That
    # distinction is the difference between an instant migration and an
    # outage on a large table.
    op.add_column(
        "users",
        sa.Column(
            "token_version",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
    )

    op.create_table(
        "revoked_tokens",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("jti", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "revoked_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_revoked_tokens")),
    )

    # UNIQUE: revoking the same token twice must not create two rows, and the
    # lookup on every refresh must be an index hit.
    op.create_index("uq_revoked_tokens_jti", "revoked_tokens", ["jti"], unique=True)

    # Supports the cleanup job's DELETE WHERE expires_at < now(). Without a
    # periodic purge this table grows forever, on the hot path of the auth
    # system.
    op.create_index("ix_revoked_tokens_expires_at", "revoked_tokens", ["expires_at"])


def downgrade() -> None:
    """Revert this migration.

    Dropping revoked_tokens un-revokes every logged-out session whose token
    has not yet expired — up to REFRESH_TOKEN_EXPIRE_DAYS of them. Dropping
    token_version resets every user to version 1, which re-validates any
    token issued before a "log out everywhere".

    Both are security regressions, not merely data loss. If you ever run this
    against production, rotate JWT_SECRET_KEY immediately afterwards: that
    invalidates every token in existence and is the only way to be sure.
    """
    op.drop_index("ix_revoked_tokens_expires_at", table_name="revoked_tokens")
    op.drop_index("uq_revoked_tokens_jti", table_name="revoked_tokens")
    op.drop_table("revoked_tokens")
    op.drop_column("users", "token_version")
