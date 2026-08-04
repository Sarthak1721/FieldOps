"""add manuals and pgvector

Revision ID: a4e91c72fb60
Revises: f9a1d63e8c25
Create Date: 2026-08-03 00:15:00.000000+00:00

Hand-written. Autogenerate cannot produce CREATE EXTENSION, does not
understand the Vector column type, and cannot express an HNSW index with
operator classes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "a4e91c72fb60"
down_revision: str | None = "f9a1d63e8c25"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Must match Settings.EMBEDDING_DIMENSIONS. Hardcoded rather than imported
#: on purpose: a migration is a HISTORICAL RECORD and must produce the same
#: schema forever. Reading it from config would mean this migration builds a
#: different column after someone changes a setting — and then replaying
#: history on a fresh database gives a different result from the one that
#: actually ran in production.
DIMENSIONS = 384


def upgrade() -> None:
    """Apply this migration."""
    # pgvector ships in our Postgres image but is not active until enabled
    # PER DATABASE. Doing it in a migration means every environment — dev,
    # test, CI, production — gets it automatically, rather than through a
    # setup step someone forgets.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "manuals",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("asset_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        # The original name is display-only. It is never used to build a
        # path: a filename is attacker-controlled input, and "../../etc/
        # passwd" is a path traversal.
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        # A UUID we generate. No user input reaches the filesystem.
        sa.Column("stored_filename", sa.String(length=255), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "processing",
                "ready",
                "failed",
                name="manual_status",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("uploaded_by_id", sa.BigInteger(), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_manuals")),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["assets.id"], name="fk_manuals_asset",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by_id"], ["users.id"], name="fk_manuals_uploader",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_manuals_asset_id", "manuals", ["asset_id"])
    # Re-uploading an identical PDF is caught before it is parsed and
    # embedded again. Embedding is the expensive step; deduplicate in front
    # of it, not after.
    op.create_index(
        "uq_manuals_asset_content",
        "manuals",
        ["asset_id", "content_hash"],
        unique=True,
    )

    op.create_table(
        "manual_chunks",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("manual_id", sa.BigInteger(), nullable=False),
        # Denormalised from manuals.asset_id so a scoped vector search does
        # not need a join on the hot path. Safe because chunks are immutable.
        sa.Column("asset_id", sa.BigInteger(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(DIMENSIONS), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_manual_chunks")),
        # CASCADE here, unlike everywhere else in this schema. A chunk is
        # DERIVED data, meaningless without its manual — deleting the manual
        # must take them, or you leave orphaned vectors polluting every
        # future search. Contrast with inspections, which are independent
        # records of work that happened and must survive.
        sa.ForeignKeyConstraint(
            ["manual_id"], ["manuals.id"], name="fk_manual_chunks_manual",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["assets.id"], name="fk_manual_chunks_asset",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_manual_chunks_manual_id", "manual_chunks", ["manual_id"])
    op.create_index("ix_manual_chunks_asset_id", "manual_chunks", ["asset_id"])

    # ---- THE VECTOR INDEX --------------------------------------------------
    #
    # Without one, similarity search is a SEQUENTIAL SCAN: Postgres computes
    # the distance from your query to EVERY stored vector. Exact, and O(n) —
    # fine at a thousand chunks, hopeless at a million.
    #
    # HNSW (Hierarchical Navigable Small World) builds a navigable graph and
    # searches it in roughly O(log n).
    #
    # HNSW vs IVFFlat, the two pgvector offers:
    #   IVFFlat  clusters vectors into lists, searches the nearest few.
    #            Faster to build, less memory — but it must be built AFTER
    #            data exists, because the clusters are derived from the data.
    #            Build it on an empty table and it is useless.
    #   HNSW     slower to build, more memory, better recall, and — crucially
    #            for us — works correctly when built on an empty table and
    #            populated afterwards. That is exactly our situation.
    #
    # THE THING PEOPLE MISS: both are APPROXIMATE. An approximate index does
    # not merely make the query faster, it can return DIFFERENT RESULTS. A
    # genuinely relevant chunk may be missed. That is a correctness trade,
    # accepted deliberately, and it is why `m` and `ef_construction` are
    # tuning knobs rather than constants — they buy recall with build time
    # and memory.
    #
    # vector_cosine_ops must match the operator the query uses (`<=>`).
    # Indexing with one distance function and querying with another means the
    # index is silently ignored and you are back to a sequential scan.
    op.execute(
        "CREATE INDEX ix_manual_chunks_embedding_hnsw "
        "ON manual_chunks USING hnsw (embedding vector_cosine_ops) "
        "WITH (m = 16, ef_construction = 64)"
    )


def downgrade() -> None:
    """Revert this migration.

    Destroys every uploaded manual's chunks and embeddings. The PDFs on disk
    survive, so re-ingestion is possible, but the embedding work is lost.

    The `vector` extension is deliberately NOT dropped: another schema in the
    same database may be using it, and dropping an extension takes its types
    with it.
    """
    op.drop_index("ix_manual_chunks_embedding_hnsw", table_name="manual_chunks")
    op.drop_index("ix_manual_chunks_asset_id", table_name="manual_chunks")
    op.drop_index("ix_manual_chunks_manual_id", table_name="manual_chunks")
    op.drop_table("manual_chunks")
    op.drop_index("uq_manuals_asset_content", table_name="manuals")
    op.drop_index("ix_manuals_asset_id", table_name="manuals")
    op.drop_table("manuals")
