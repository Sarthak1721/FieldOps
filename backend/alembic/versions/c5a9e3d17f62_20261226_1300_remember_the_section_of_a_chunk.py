"""remember the section of a chunk

Revision ID: c5a9e3d17f62
Revises: b7d40e9a15c2
Create Date: 2026-12-26 13:00:00.000000+00:00

A chunk of a PDF says which page it is from. Markdown has no pages, so a chunk
of a Markdown guide says which section: "Mitigation › Defrag".

Every guide so far is a PDF, so there is nothing to fill in.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5a9e3d17f62"
down_revision: str | None = "b7d40e9a15c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply this migration."""
    op.add_column("guide_chunks", sa.Column("section", sa.String(length=300)))


def downgrade() -> None:
    """Revert this migration.

    The version before this one can only READ PDFs. A Markdown guide stays
    searchable, without the names of its sections, until something needs to
    index it again.
    """
    op.drop_column("guide_chunks", "section")
