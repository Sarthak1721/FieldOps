"""search guides by words too

Revision ID: d2f6b8a1c073
Revises: c5a9e3d17f62
Create Date: 2026-12-26 13:10:00.000000+00:00

Until now a guide could only be found by meaning. This adds what a search by
words needs: a heading for every chunk, a tsvector that Postgres keeps up to
date by itself, and an index on it.

EVERY GUIDE IS INDEXED AGAIN. The old chunks were embedded without the name of
their guide, and a vector cannot be corrected afterwards. The uploaded files are
still there, so the worker rebuilds everything from those. It starts as soon as
it is running, and a guide can be found again once it has been processed.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d2f6b8a1c073"
down_revision: str | None = "c5a9e3d17f62"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this migration."""
    # First, because no old row could fill in the NOT NULL heading.
    op.execute("TRUNCATE guide_chunks")

    op.add_column("guide_chunks", sa.Column("heading", sa.Text(), nullable=False))
    op.add_column(
        "guide_chunks",
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            sa.Computed(
                """
                setweight(to_tsvector('english'::regconfig, heading), 'A'::"char") ||
                setweight(to_tsvector('english'::regconfig, content), 'B'::"char")
                """,
                persisted=True,
            ),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_guide_chunks_search_vector",
        "guide_chunks",
        ["search_vector"],
        postgresql_using="gin",
    )

    # Failed guides stay failed: whatever was wrong with the file still is.
    op.execute("UPDATE guides SET status = 'pending' WHERE status = 'ready'")


def downgrade() -> None:
    """Revert this migration.

    Chunks and their embeddings survive, so everything stays searchable by
    meaning.
    """
    op.drop_index("ix_guide_chunks_search_vector", table_name="guide_chunks")
    op.drop_column("guide_chunks", "search_vector")
    op.drop_column("guide_chunks", "heading")
