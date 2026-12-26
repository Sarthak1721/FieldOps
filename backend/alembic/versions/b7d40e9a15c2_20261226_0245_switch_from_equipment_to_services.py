"""switch from equipment to services

Revision ID: b7d40e9a15c2
Revises: a4e91c72fb60
Create Date: 2026-12-26 02:45:00.000000+00:00

FieldOps used to track industrial equipment. It now helps software teams fix
the services they run: assets become services, inspections become incidents,
and manuals become guides.

THIS DELETES THE EQUIPMENT DATA, ON PURPOSE. A rename that kept the rows would
be easy to write, and it would be wrong: a boiler feed pump is not a website,
and an inspection that passed is not an incident. Every row would have to be
cleaned up by hand, starting with working out which ones they are.

User accounts are kept, with their roles translated:

    technician  ->  engineer
    supervisor  ->  lead
    admin       ->  admin

The equipment version is still there under the Git tag `equipment-version`. To
run it again on this database, downgrade first: that brings its tables back,
empty.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "b7d40e9a15c2"
down_revision: str | None = "a4e91c72fb60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Hardcoded rather than read from Settings: a migration is a HISTORICAL
#: RECORD and must build the same schema forever.
DIMENSIONS = 384


def _enum(name: str, *values: str) -> sa.Enum:
    """VARCHAR + CHECK, the way every enum in this schema is stored."""
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True)


def _timestamps() -> tuple[sa.Column, sa.Column]:
    return tuple(
        sa.Column(
            name,
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        )
        for name in ("created_at", "updated_at")
    )


def upgrade() -> None:
    """Apply this migration."""
    _translate_roles(
        {"technician": "engineer", "supervisor": "lead"},
        allowed=("engineer", "lead", "admin"),
        default="engineer",
    )

    # Children before parents, or the foreign keys refuse. Dropping a table
    # takes its indexes and constraints with it.
    op.drop_table("manual_chunks")
    op.drop_table("manuals")
    op.drop_table("inspections")
    op.drop_table("assets")

    _create_services()
    _create_incidents()
    _create_documents("guide", owner="service")


def downgrade() -> None:
    """Revert this migration.

    Restores the SCHEMA, never the CONTENTS: every service, incident and guide
    is destroyed, and the equipment tables come back empty. Accounts survive
    in both directions.
    """
    op.drop_table("guide_chunks")
    op.drop_table("guides")
    op.drop_table("incidents")
    op.drop_table("services")

    _create_equipment()
    _create_documents("manual", owner="asset")

    _translate_roles(
        {"engineer": "technician", "lead": "supervisor"},
        allowed=("technician", "supervisor", "admin"),
        default="technician",
    )


def _translate_roles(
    names: dict[str, str], *, allowed: tuple[str, ...], default: str
) -> None:
    """Rename role values, keeping every account.

    THE ORDER IS THE WHOLE TRICK. With the old CHECK in place no row can hold a
    new value, and with the new one in place no row may still hold an old one.
    So: drop the rule, change the rows, add the new rule.
    """
    op.drop_constraint(op.f("ck_users_user_role"), "users", type_="check")

    # Wide enough for both sets while the rows change over, then exactly as
    # wide as the model declares.
    op.alter_column("users", "role", type_=sa.String(length=10))
    for old, new in names.items():
        op.execute(f"UPDATE users SET role = '{new}' WHERE role = '{old}'")
    op.alter_column(
        "users",
        "role",
        type_=sa.String(length=max(len(value) for value in allowed)),
        server_default=default,
    )

    values = ", ".join(f"'{value}'" for value in allowed)
    op.create_check_constraint("user_role", "users", f"role IN ({values})")


def _create_services() -> None:
    op.create_table(
        "services",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("slug", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "service_type",
            _enum(
                "service_type",
                "website",
                "api",
                "database",
                "queue",
                "cache",
                "server",
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            _enum("service_status", "healthy", "down", "retired"),
            server_default="healthy",
            nullable=False,
        ),
        sa.Column(
            "criticality",
            _enum("service_criticality", "low", "medium", "high", "critical"),
            server_default="medium",
            nullable=False,
        ),
        sa.Column("team", sa.String(length=200), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_services")),
    )
    # Unique among LIVE rows only, so a deleted service does not burn its name.
    op.create_index(
        "uq_services_slug_active",
        "services",
        ["slug"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "ix_services_status_criticality", "services", ["status", "criticality"]
    )
    op.create_index("ix_services_team", "services", ["team"])
    op.create_index(
        "ix_services_alive",
        "services",
        ["id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def _create_incidents() -> None:
    op.create_table(
        "incidents",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("service_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "severity",
            _enum("incident_severity", "warning", "critical"),
            nullable=False,
        ),
        sa.Column(
            "status",
            _enum("incident_status", "open", "acknowledged", "resolved"),
            server_default="open",
            nullable=False,
        ),
        # When it STARTED, which is not when somebody wrote it down.
        sa.Column(
            "opened_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("opened_by_id", sa.BigInteger(), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_by_id", sa.BigInteger(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by_id", sa.BigInteger(), nullable=True),
        sa.Column("resolution", sa.Text(), nullable=True),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_incidents")),
        # RESTRICT everywhere: neither deleting a service nor deleting a user
        # may quietly take the history with it.
        sa.ForeignKeyConstraint(
            ["service_id"], ["services.id"], name="fk_incidents_service",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["opened_by_id"], ["users.id"], name="fk_incidents_opened_by",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["acknowledged_by_id"], ["users.id"],
            name="fk_incidents_acknowledged_by", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by_id"], ["users.id"], name="fk_incidents_resolved_by",
            ondelete="RESTRICT",
        ),
        # A status that contradicts the rest of the row cannot be stored, no
        # matter what wrote it.
        sa.CheckConstraint(
            "status <> 'acknowledged' OR "
            "(acknowledged_at IS NOT NULL AND acknowledged_by_id IS NOT NULL)",
            name="acknowledged_has_owner",
        ),
        sa.CheckConstraint(
            "(status = 'resolved') = (resolved_at IS NOT NULL) AND "
            "(status = 'resolved') = (resolved_by_id IS NOT NULL) AND "
            "(status = 'resolved') = (resolution IS NOT NULL)",
            name="resolved_has_details",
        ),
    )
    op.create_index(
        "ix_incidents_service_id_opened_at",
        "incidents",
        ["service_id", sa.text("opened_at DESC")],
    )
    # "What is broken right now?" Partial, so it holds the three open
    # incidents and not the three thousand resolved ones.
    op.create_index(
        "ix_incidents_unresolved",
        "incidents",
        [sa.text("opened_at DESC")],
        postgresql_where=sa.text("status <> 'resolved'"),
    )
    op.create_index("ix_incidents_opened_by_id", "incidents", ["opened_by_id"])
    op.create_index(
        "ix_incidents_acknowledged_by_id", "incidents", ["acknowledged_by_id"]
    )
    op.create_index("ix_incidents_resolved_by_id", "incidents", ["resolved_by_id"])


def _create_documents(doc: str, *, owner: str) -> None:
    """An uploaded PDF and its embedded chunks: `guides`, or `manuals` before.

    Exactly the same two tables in both directions, only the names differ. See
    a4e91c72fb60 for why each index and foreign key is the way it is.
    """
    docs, chunks, owner_id = f"{doc}s", f"{doc}_chunks", f"{owner}_id"

    op.create_table(
        docs,
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column(owner_id, sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("stored_filename", sa.String(length=255), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column(
            "status",
            _enum(f"{doc}_status", "pending", "processing", "ready", "failed"),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("uploaded_by_id", sa.BigInteger(), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{docs}")),
        sa.ForeignKeyConstraint(
            [owner_id], [f"{owner}s.id"], name=f"fk_{docs}_{owner}",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by_id"], ["users.id"], name=f"fk_{docs}_uploader",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(f"ix_{docs}_{owner_id}", docs, [owner_id])
    op.create_index(
        f"uq_{docs}_{owner}_content", docs, [owner_id, "content_hash"], unique=True
    )

    op.create_table(
        chunks,
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column(f"{doc}_id", sa.BigInteger(), nullable=False),
        sa.Column(owner_id, sa.BigInteger(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(DIMENSIONS), nullable=False),
        _timestamps()[0],
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{chunks}")),
        # CASCADE, unlike everywhere else: a chunk is derived from its
        # document and means nothing without it.
        sa.ForeignKeyConstraint(
            [f"{doc}_id"], [f"{docs}.id"], name=f"fk_{chunks}_{doc}",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            [owner_id], [f"{owner}s.id"], name=f"fk_{chunks}_{owner}",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(f"ix_{chunks}_{doc}_id", chunks, [f"{doc}_id"])
    op.create_index(f"ix_{chunks}_{owner_id}", chunks, [owner_id])
    op.execute(
        f"CREATE INDEX ix_{chunks}_embedding_hnsw "
        f"ON {chunks} USING hnsw (embedding vector_cosine_ops) "
        "WITH (m = 16, ef_construction = 64)"
    )


def _create_equipment() -> None:
    """`assets` and `inspections`, as a4e91c72fb60 left them. Downgrade only."""
    op.create_table(
        "assets",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("tag", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column(
            "asset_type",
            _enum(
                "asset_type",
                "pump",
                "compressor",
                "valve",
                "motor",
                "heat_exchanger",
                "turbine",
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            _enum(
                "asset_status", "operational", "under_maintenance", "decommissioned"
            ),
            server_default="operational",
            nullable=False,
        ),
        sa.Column(
            "criticality",
            _enum("asset_criticality", "low", "medium", "high", "critical"),
            server_default="medium",
            nullable=False,
        ),
        sa.Column("manufacturer", sa.String(length=120), nullable=True),
        sa.Column("model_number", sa.String(length=120), nullable=True),
        sa.Column("serial_number", sa.String(length=120), nullable=True),
        sa.Column("location", sa.String(length=200), nullable=False),
        sa.Column("installed_on", sa.Date(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        *_timestamps(),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assets")),
    )
    op.create_index("ix_assets_location", "assets", ["location"])
    op.create_index(
        "ix_assets_status_criticality", "assets", ["status", "criticality"]
    )
    live = sa.text("deleted_at IS NULL")
    op.create_index("ix_assets_alive", "assets", ["id"], postgresql_where=live)
    op.create_index(
        "uq_assets_tag_active", "assets", ["tag"], unique=True, postgresql_where=live
    )

    op.create_table(
        "inspections",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("asset_id", sa.BigInteger(), nullable=False),
        sa.Column("inspector_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "performed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "result",
            _enum("inspection_result", "pass", "needs_attention", "fail"),
            nullable=False,
        ),
        sa.Column("findings", sa.Text(), nullable=True),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inspections")),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["assets.id"], name="fk_inspections_asset",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["inspector_id"], ["users.id"], name="fk_inspections_inspector",
            ondelete="RESTRICT",
        ),
    )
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
