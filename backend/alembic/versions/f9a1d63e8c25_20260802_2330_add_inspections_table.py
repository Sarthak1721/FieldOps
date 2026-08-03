"""add inspections table

Revision ID: f9a1d63e8c25
Revises: e7c2f04b8a13
Create Date: 2026-08-02 23:30:00.000000+00:00

Hand-written again: the composite indexes use DESC ordering, which
autogenerate does not reproduce reliably.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f9a1d63e8c25"
down_revision: str | None = "e7c2f04b8a13"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this migration."""
    op.create_table(
        "inspections",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("asset_id", sa.BigInteger(), nullable=False),
        sa.Column("inspector_id", sa.BigInteger(), nullable=False),
        # performed_at is WHEN THE WORK HAPPENED, distinct from created_at
        # which is when the row reached the database. A technician inspecting
        # a pump at 06:00 in a plant with no signal, syncing at 18:00, needs
        # both — conflating them corrupts every maintenance-interval
        # calculation you will ever run.
        sa.Column(
            "performed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "result",
            sa.Enum(
                "pass",
                "needs_attention",
                "fail",
                name="inspection_result",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("findings", sa.Text(), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inspections")),
        # ON DELETE RESTRICT, not CASCADE.
        #
        # CASCADE would destroy an asset's entire maintenance history the
        # moment someone deleted the asset. SET NULL would leave orphaned
        # inspections nobody can interpret. RESTRICT makes the database
        # refuse — which in normal operation never fires, because assets are
        # SOFT-deleted. It exists to stop a hard DELETE at a psql prompt
        # silently taking the history with it.
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["assets.id"],
            name="fk_inspections_asset",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["inspector_id"],
            ["users.id"],
            name="fk_inspections_inspector",
            ondelete="RESTRICT",
        ),
    )

    # EVERY FOREIGN KEY NEEDS AN INDEX ON THE REFERENCING SIDE, and Postgres
    # does not create one for you — it indexes the primary key being pointed
    # AT, never the column pointing. Without these, "inspections for asset 14"
    # is a sequential scan, and the RESTRICT check itself scans the whole
    # table on every asset delete.
    #
    # Missing FK indexes are one of the most common reasons a schema that was
    # fine at ten thousand rows becomes unusable at ten million.
    #
    # Composite with DESC because the real query is "the most recent
    # inspections for this asset" — Postgres then satisfies the filter AND the
    # sort from one index, with no separate sort step.
    op.create_index(
        "ix_inspections_asset_id_performed_at",
        "inspections",
        ["asset_id", sa.text("performed_at DESC")],
    )
    op.create_index("ix_inspections_inspector_id", "inspections", ["inspector_id"])
    op.create_index(
        "ix_inspections_result_performed_at",
        "inspections",
        ["result", sa.text("performed_at DESC")],
    )


def downgrade() -> None:
    """Revert this migration.

    Destroys every inspection record. There is no way back short of a backup.
    """
    op.drop_index("ix_inspections_result_performed_at", table_name="inspections")
    op.drop_index("ix_inspections_inspector_id", table_name="inspections")
    op.drop_index("ix_inspections_asset_id_performed_at", table_name="inspections")
    op.drop_table("inspections")
