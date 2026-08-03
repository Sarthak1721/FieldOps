"""The Asset ORM model — a physical piece of industrial equipment.

A pump, compressor, valve, motor or heat exchanger that field technicians
inspect and maintain. This is the root entity of the whole domain: in Phase 5
inspections hang off it, and in Phase 6 equipment manuals are indexed against it.
"""

import enum
from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Date, DateTime, Enum, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    # Import ONLY for type checkers. At runtime this block does not execute,
    # which is what breaks the import cycle: app.models.inspection imports
    # this module, so importing it back here for real would deadlock.
    # SQLAlchemy resolves the string "Inspection" from its registry instead.
    from app.models.inspection import Inspection


class AssetType(str, enum.Enum):
    """What kind of equipment this is.

    Inheriting from `str` as well as `enum.Enum` makes members behave like
    strings: AssetType.PUMP == "pump" is True, and json.dumps works without a
    custom encoder. Pydantic and FastAPI both rely on this.
    """

    PUMP = "pump"
    COMPRESSOR = "compressor"
    VALVE = "valve"
    MOTOR = "motor"
    HEAT_EXCHANGER = "heat_exchanger"
    TURBINE = "turbine"


class AssetStatus(str, enum.Enum):
    """Where the asset is in its operational lifecycle."""

    OPERATIONAL = "operational"
    UNDER_MAINTENANCE = "under_maintenance"
    DECOMMISSIONED = "decommissioned"


#: Which status changes the domain permits.
#:
#: A STATE MACHINE expressed as data rather than as a pile of if-statements.
#: Written this way it is readable at a glance, testable without running the
#: service, and a new state is one dictionary entry instead of an audit of
#: every branch in the codebase.
#:
#: DECOMMISSIONED is TERMINAL — its entry is deliberately empty. Equipment
#: that has been removed from service does not come back; a replacement is a
#: new asset with its own history. Encoding that here means the rule cannot be
#: bypassed by a future endpoint that forgets about it.
#:
#:     OPERATIONAL  ⇄  UNDER_MAINTENANCE
#:          │                │
#:          └──────┬─────────┘
#:                 ▼
#:          DECOMMISSIONED   (terminal)
ALLOWED_STATUS_TRANSITIONS: dict[AssetStatus, frozenset[AssetStatus]] = {
    AssetStatus.OPERATIONAL: frozenset(
        {AssetStatus.UNDER_MAINTENANCE, AssetStatus.DECOMMISSIONED}
    ),
    AssetStatus.UNDER_MAINTENANCE: frozenset(
        {AssetStatus.OPERATIONAL, AssetStatus.DECOMMISSIONED}
    ),
    AssetStatus.DECOMMISSIONED: frozenset(),
}


class AssetCriticality(str, enum.Enum):
    """Business impact if this asset fails.

    Drives maintenance prioritisation: a CRITICAL pump failing stops the
    plant; a LOW one is an inconvenience.
    """

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


def _enum_column(enum_class: type[enum.Enum], name: str) -> Enum:
    """Build a VARCHAR + CHECK column for a Python enum.

    WHY native_enum=False — this is a real production decision.

    Postgres has a first-class ENUM type, and SQLAlchemy will use it by
    default. It is genuinely nice: 4 bytes on disk, type-checked by the
    database. But changing one is painful:

      * adding a value needs ALTER TYPE ... ADD VALUE, which historically
        could not run inside a transaction — so it could not be safely
        combined with other changes in one migration,
      * REMOVING or RENAMING a value has no direct DDL at all. You create a
        new type, rewrite every column that uses it, and drop the old one,
      * the type is a database-wide object, so two tables sharing an enum
        become coupled in a way that is invisible in your model files.

    native_enum=False emits VARCHAR + a CHECK constraint instead. You lose a
    few bytes and gain the ability to change the allowed values in an
    ordinary, reversible, transactional migration. For a domain whose
    vocabulary WILL grow — and asset types always grow — that trade is
    correct.

    values_callable is required and easy to miss: without it SQLAlchemy
    stores the member NAME ("HEAT_EXCHANGER") rather than its VALUE
    ("heat_exchanger"), so your database contents stop matching your API.
    """
    return Enum(
        enum_class,
        name=name,                                    # names the CHECK constraint
        native_enum=False,                            # VARCHAR + CHECK, not a PG type
        # REQUIRED, and easy to miss. Since SQLAlchemy 1.4 this defaults to
        # FALSE, so native_enum=False alone gives you a plain VARCHAR with
        # NOTHING enforcing the allowed values — any string would insert
        # happily. The Python enum would still validate in the ORM, but a
        # bulk COPY, a migration, or a DBA at a psql prompt would not be
        # checked at all. Constraints belong in the database, because the
        # database is the only thing every writer goes through.
        create_constraint=True,
        # Without values_callable SQLAlchemy stores the member NAME
        # ("HEAT_EXCHANGER") rather than its VALUE ("heat_exchanger"), so
        # your database contents stop matching your API.
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class Asset(Base, TimestampMixin):
    """A physical piece of equipment tracked by FieldOps.

    Inherits Base (ORM registration + metadata) and TimestampMixin
    (created_at / updated_at). Order matters: mixins first is also common,
    but keeping Base first matches SQLAlchemy's own documentation.
    """

    __tablename__ = "assets"

    # --- Identity -----------------------------------------------------------
    # SURROGATE primary key: a meaningless integer owned by the database.
    #
    # The alternative is a NATURAL key — using `tag` ("PUMP-014") as the PK.
    # Tempting, because it is already unique. Avoid it:
    #   * natural keys change. A plant renumbers its equipment and now every
    #     foreign key in every table must be rewritten,
    #   * they are wider, so every index and every FK costs more,
    #   * a typo at creation time becomes a permanent, unfixable identity.
    # Surrogate keys are stable precisely BECAUSE they are meaningless.
    #
    # BigInteger, not Integer: a 32-bit key caps out at ~2.1 billion. That is
    # plenty for assets, but the cost of choosing BigInteger now is 4 bytes,
    # and the cost of migrating a PK on a live table later is an outage.
    #
    # NOTE: this id is sequential and we expose it in URLs. Sequential public
    # ids leak information — a competitor can read /assets/1 and /assets/9000
    # and infer your scale. For an externally-facing API you would add a
    # separate public UUID column. Deferred deliberately, not overlooked.
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    # The human-facing identifier stencilled on the equipment itself.
    #
    # NOTE there is no `unique=True` here any more. Uniqueness is enforced by
    # a PARTIAL unique index declared in __table_args__ below, scoped to rows
    # that are not soft-deleted. See the comment there — this is the single
    # most-missed consequence of adopting soft deletes.
    tag: Mapped[str] = mapped_column(String(50), nullable=False)

    name: Mapped[str] = mapped_column(String(200), nullable=False)

    # --- Classification -----------------------------------------------------
    asset_type: Mapped[AssetType] = mapped_column(
        _enum_column(AssetType, "asset_type"), nullable=False
    )
    status: Mapped[AssetStatus] = mapped_column(
        _enum_column(AssetStatus, "asset_status"),
        nullable=False,
        default=AssetStatus.OPERATIONAL,
        server_default=AssetStatus.OPERATIONAL.value,
    )
    criticality: Mapped[AssetCriticality] = mapped_column(
        _enum_column(AssetCriticality, "asset_criticality"),
        nullable=False,
        default=AssetCriticality.MEDIUM,
        server_default=AssetCriticality.MEDIUM.value,
    )

    # --- Physical description -----------------------------------------------
    # Nullable because this data is often unknown when an asset is first
    # registered — a technician creates the record from a nameplate photo and
    # fills in details later. Model your domain's REAL uncertainty; forcing a
    # value teaches users to type "UNKNOWN", which is worse than NULL because
    # you cannot query for it consistently.
    manufacturer: Mapped[str | None] = mapped_column(String(120))
    model_number: Mapped[str | None] = mapped_column(String(120))
    serial_number: Mapped[str | None] = mapped_column(String(120))

    # Free text for now: "Building 4 / Level 2 / Pump House".
    # Deliberately NOT a foreign key to a Location table yet. Normalising
    # this is correct eventually, but doing it before we know how locations
    # are actually used would be guessing. Start denormalised, normalise when
    # the requirement is real.
    location: Mapped[str] = mapped_column(String(200), nullable=False)

    # Date, not DateTime: nobody records the minute a pump was installed, and
    # storing a fake midnight timestamp invites timezone bugs for no benefit.
    installed_on: Mapped[date | None] = mapped_column(Date)

    # Text, not String(n): unbounded free-form notes. In Postgres there is no
    # performance difference between TEXT and VARCHAR — the length limit is a
    # CONSTRAINT, not an optimisation. Use String(n) when the limit is a real
    # business rule, Text when it is not.
    notes: Mapped[str | None] = mapped_column(Text)

    # --- Soft delete --------------------------------------------------------
    # NULL means "alive". A timestamp means "deleted at that moment".
    #
    # WHY A TIMESTAMP AND NOT A BOOLEAN `is_deleted`:
    # a boolean answers "is it gone?"; a timestamp also answers "since when?",
    # which is the question every audit and every incident actually asks. It
    # costs the same 8 bytes and you can always derive the boolean.
    #
    # WHY SOFT DELETE AT ALL:
    #   * users delete things by accident, and "restore it" is a five-minute
    #     job instead of a backup restore,
    #   * in Phase 5 inspections will reference assets. Hard-deleting an asset
    #     would either orphan or cascade-destroy its entire history,
    #   * regulated industries frequently require records to be retained.
    #
    # WHAT IT COSTS — and this is the part people underestimate: EVERY query
    # must now remember `WHERE deleted_at IS NULL`. Forget it once and deleted
    # rows reappear in a report. That is why the filter lives in the
    # repository and nowhere else.
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )

    # --- Relationships ------------------------------------------------------
    # The other side of Inspection.asset.
    #
    # lazy="raise" for the same reason as there: touching asset.inspections
    # without having explicitly loaded it is an error, not a silent query.
    # Loop over 50 assets touching .inspections and you would otherwise emit
    # 51 queries and never notice until production.
    #
    # The type is a STRING ("Inspection"), because app.models.inspection
    # imports THIS module. A real import here would be circular; SQLAlchemy
    # resolves the name later, once every model is registered.
    #
    # No cascade="all, delete-orphan": deleting an asset must NOT delete its
    # inspection history. The database enforces that with ON DELETE RESTRICT,
    # and adding a cascade here would have the ORM cheerfully delete the
    # children first and defeat it.
    inspections: Mapped[list["Inspection"]] = relationship(
        lazy="raise",
        back_populates="asset",
        order_by="Inspection.performed_at.desc()",
    )

    @property
    def is_deleted(self) -> bool:
        """Convenience read. Never use this INSTEAD of filtering in SQL —
        loading a million rows to filter them in Python is not filtering."""
        return self.deleted_at is not None

    # --- Indexes ------------------------------------------------------------
    # Declared together so the access patterns they serve are visible in one
    # place, rather than scattered across column definitions.
    #
    # An index makes reads fast and writes slower — it is a second data
    # structure the database must keep in sync on every INSERT and UPDATE.
    # Index what you FILTER, SORT or JOIN on. Never index "just in case".
    #
    # Note the `None` first argument: that hands naming to the convention in
    # db/base.py rather than hardcoding a string. A hand-written name works
    # today and drifts tomorrow — the convention cannot drift, because it is
    # applied mechanically to every constraint in the project.
    #
    __table_args__ = (
        # ---- Tag uniqueness, scoped to LIVE rows only ----------------------
        #
        # THE SOFT-DELETE TRAP, and almost everyone hits it:
        #
        # With a plain UNIQUE(tag), soft-deleting PUMP-014 leaves the row in
        # the table. Creating a NEW PUMP-014 then fails with a duplicate-key
        # error pointing at a row the user cannot see and believes they
        # deleted. It looks like a database bug and is impossible to explain.
        #
        # A PARTIAL unique index — one with a WHERE clause — fixes it. The
        # index only contains rows where deleted_at IS NULL, so deleted rows
        # simply are not in it and cannot collide.
        #
        #   CREATE UNIQUE INDEX uq_assets_tag_active ON assets (tag)
        #   WHERE deleted_at IS NULL;
        #
        # Partial indexes are a Postgres feature (MySQL has no equivalent),
        # which is why `postgresql_where` is dialect-prefixed. They are also
        # smaller and faster than a full index, because they index fewer rows.
        #
        # Named explicitly rather than via the convention: the convention's
        # `uq` template applies to UniqueConstraint objects, not to Index
        # objects, so an unnamed one here would get an `ix_` prefix and
        # misrepresent what it does.
        Index(
            "uq_assets_tag_active",
            "tag",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        # ---- Access-pattern indexes ----------------------------------------
        # Note the `None` first argument: that hands naming to the convention
        # in db/base.py rather than hardcoding a string. A hand-written name
        # works today and drifts tomorrow.
        #
        # Composite index for the main list view, which filters by status and
        # orders by criticality. Column ORDER matters: Postgres can use a
        # composite index for a query filtering on status alone (a leading
        # prefix), but not for one filtering on criticality alone.
        # Resolves to: ix_assets_status_criticality
        Index(None, "status", "criticality"),
        # Technicians browse by location constantly.
        # Resolves to: ix_assets_location
        Index(None, "location"),
        # EVERY list query now filters on deleted_at. Indexing it partially —
        # only the live rows — keeps the index tiny, because in a healthy
        # system the overwhelming majority of rows are alive.
        Index(
            "ix_assets_alive",
            "id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    def __repr__(self) -> str:
        """Developer-facing representation. Shows identity, never bulk data.

        Appears in logs, debugger views and test failures. Keep it short and
        make sure it can never leak sensitive fields.
        """
        return f"<Asset id={self.id} tag={self.tag!r} status={self.status.value!r}>"
