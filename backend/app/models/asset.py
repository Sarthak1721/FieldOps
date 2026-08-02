"""The Asset ORM model — a physical piece of industrial equipment.

A pump, compressor, valve, motor or heat exchanger that field technicians
inspect and maintain. This is the root entity of the whole domain: in Phase 5
inspections hang off it, and in Phase 6 equipment manuals are indexed against it.
"""

import enum
from datetime import date

from sqlalchemy import BigInteger, Date, Enum, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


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
    # UNIQUE because two assets cannot share a tag, and INDEXED because
    # technicians look assets up by tag constantly.
    tag: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)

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
    # There is no index on `tag` here: it is unique=True, and Postgres
    # implements UNIQUE with an index. Adding one would create a second,
    # redundant index — a common and purely wasteful mistake.
    __table_args__ = (
        # Composite index for the main list view, which filters by status and
        # orders by criticality. Column ORDER matters: Postgres can use a
        # composite index for a query filtering on status alone (a leading
        # prefix), but not for one filtering on criticality alone.
        # Resolves to: ix_assets_status_criticality
        Index(None, "status", "criticality"),
        # Technicians browse by location constantly.
        # Resolves to: ix_assets_location
        Index(None, "location"),
    )

    def __repr__(self) -> str:
        """Developer-facing representation. Shows identity, never bulk data.

        Appears in logs, debugger views and test failures. Keep it short and
        make sure it can never leak sensitive fields.
        """
        return f"<Asset id={self.id} tag={self.tag!r} status={self.status.value!r}>"
