"""The Service ORM model — something that can break and has to be fixed.

A website, an API, a database, a queue. This is the root entity of the whole
domain: incidents are opened against a service, and guides that explain how to
fix it are attached to it.

A WORD ABOUT THE WORD "SERVICE", because this codebase uses it twice. Here it
means the thing being looked after, which is what every on-call tool calls it.
The business-logic layer in app/services/ keeps its usual name too. To avoid a
`ServiceService`, the business rules for THIS entity live in ServiceCatalog.
"""

import enum
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, Enum, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    # Import ONLY for type checkers. At runtime this block does not execute,
    # which is what breaks the import cycle: app.models.incident imports this
    # module, so importing it back here for real would deadlock. SQLAlchemy
    # resolves the string "Incident" from its registry instead.
    from app.models.incident import Incident


class ServiceType(str, enum.Enum):
    """What kind of thing this is.

    Inheriting from `str` as well as `enum.Enum` makes members behave like
    strings: ServiceType.API == "api" is True, and json.dumps works without a
    custom encoder. Pydantic and FastAPI both rely on this.
    """

    WEBSITE = "website"
    API = "api"
    DATABASE = "database"
    QUEUE = "queue"
    CACHE = "cache"
    SERVER = "server"


class ServiceStatus(str, enum.Enum):
    """Is it working, right now?"""

    HEALTHY = "healthy"
    DOWN = "down"
    RETIRED = "retired"


#: Which status changes the domain permits.
#:
#: A STATE MACHINE expressed as data rather than as a pile of if-statements.
#: Written this way it is readable at a glance, testable without running
#: anything, and a new state is one dictionary entry instead of an audit of
#: every branch in the codebase.
#:
#: RETIRED is TERMINAL — its entry is deliberately empty. A service that was
#: switched off does not come back; its replacement is a new service with its
#: own history. Encoding that here means the rule cannot be bypassed by a
#: future endpoint that forgets about it.
#:
#:     HEALTHY  ⇄  DOWN
#:         │        │
#:         └───┬────┘
#:             ▼
#:          RETIRED   (terminal)
#:
#: Most HEALTHY ⇄ DOWN moves are not made by a person at all. Opening and
#: resolving critical incidents makes them; see IncidentService.
ALLOWED_STATUS_TRANSITIONS: dict[ServiceStatus, frozenset[ServiceStatus]] = {
    ServiceStatus.HEALTHY: frozenset({ServiceStatus.DOWN, ServiceStatus.RETIRED}),
    ServiceStatus.DOWN: frozenset({ServiceStatus.HEALTHY, ServiceStatus.RETIRED}),
    ServiceStatus.RETIRED: frozenset(),
}


class ServiceCriticality(str, enum.Enum):
    """How much it matters when this service is down.

    Decides what gets fixed first: a CRITICAL checkout failing stops the
    company taking money; a LOW internal report can wait until morning.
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
    vocabulary WILL grow — and service types always grow — that trade is
    correct.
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
        # Without values_callable SQLAlchemy stores the member NAME ("API")
        # rather than its VALUE ("api"), so your database contents stop
        # matching your API.
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class Service(Base, TimestampMixin):
    """Something FieldOps looks after.

    Inherits Base (ORM registration + metadata) and TimestampMixin
    (created_at / updated_at). Order matters: mixins first is also common,
    but keeping Base first matches SQLAlchemy's own documentation.
    """

    __tablename__ = "services"

    # --- Identity -----------------------------------------------------------
    # SURROGATE primary key: a meaningless integer owned by the database.
    #
    # The alternative is a NATURAL key — using `slug` ("checkout-api") as the
    # PK. Tempting, because it is already unique. Avoid it:
    #   * natural keys change. A team renames its service and now every
    #     foreign key in every table must be rewritten,
    #   * they are wider, so every index and every FK costs more,
    #   * a typo at creation time becomes a permanent, unfixable identity.
    # Surrogate keys are stable precisely BECAUSE they are meaningless.
    #
    # BigInteger, not Integer: a 32-bit key caps out at ~2.1 billion. That is
    # plenty for services, but the cost of choosing BigInteger now is 4 bytes,
    # and the cost of migrating a PK on a live table later is an outage.
    #
    # NOTE: this id is sequential and we expose it in URLs. Sequential public
    # ids leak information — a competitor can read /services/1 and
    # /services/900 and infer your scale. For an externally-facing API you
    # would add a separate public UUID column. Deferred deliberately, not
    # overlooked.
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    # The short name engineers actually type: "checkout-api". It is also the
    # name a monitoring tool would put in an alert, which is why it is unique
    # and has a fixed format instead of being free text.
    #
    # NOTE there is no `unique=True` here. Uniqueness is enforced by a PARTIAL
    # unique index declared in __table_args__ below, scoped to rows that are
    # not soft-deleted. See the comment there — this is the single most-missed
    # consequence of adopting soft deletes.
    slug: Mapped[str] = mapped_column(String(50), nullable=False)

    name: Mapped[str] = mapped_column(String(200), nullable=False)

    # --- Classification -----------------------------------------------------
    service_type: Mapped[ServiceType] = mapped_column(
        _enum_column(ServiceType, "service_type"), nullable=False
    )
    status: Mapped[ServiceStatus] = mapped_column(
        _enum_column(ServiceStatus, "service_status"),
        nullable=False,
        default=ServiceStatus.HEALTHY,
        server_default=ServiceStatus.HEALTHY.value,
    )
    criticality: Mapped[ServiceCriticality] = mapped_column(
        _enum_column(ServiceCriticality, "service_criticality"),
        nullable=False,
        default=ServiceCriticality.MEDIUM,
        server_default=ServiceCriticality.MEDIUM.value,
    )

    # --- Who and where ------------------------------------------------------
    # Who owns it: "Payments". REQUIRED, because the first question in any
    # incident is "whose is this?", and a service nobody owns is one nobody
    # fixes.
    #
    # Free text for now, deliberately NOT a foreign key to a teams table.
    # Normalising this is correct eventually, but doing it before we know how
    # teams are actually used would be guessing. Start denormalised, normalise
    # when the requirement is real.
    team: Mapped[str] = mapped_column(String(200), nullable=False)

    # Nullable because plenty of services have no address to open: a queue, a
    # nightly job. Model your domain's REAL uncertainty; forcing a value
    # teaches people to type "n/a", which is worse than NULL because you
    # cannot query for it consistently.
    url: Mapped[str | None] = mapped_column(String(500))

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
    #   * people delete things by accident, and "restore it" is a five-minute
    #     job instead of a backup restore,
    #   * incidents reference services. Hard-deleting a service would either
    #     orphan or cascade-destroy its entire history, and "has this broken
    #     before?" is worth more than the row it costs,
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
    # The other side of Incident.service.
    #
    # lazy="raise" for the same reason as there: touching service.incidents
    # without having explicitly loaded it is an error, not a silent query.
    # Loop over 50 services touching .incidents and you would otherwise emit
    # 51 queries and never notice until production.
    #
    # The type is a STRING ("Incident"), because app.models.incident imports
    # THIS module. A real import here would be circular; SQLAlchemy resolves
    # the name later, once every model is registered.
    #
    # No cascade="all, delete-orphan": deleting a service must NOT delete its
    # incident history. The database enforces that with ON DELETE RESTRICT,
    # and adding a cascade here would have the ORM cheerfully delete the
    # children first and defeat it.
    incidents: Mapped[list["Incident"]] = relationship(
        lazy="raise",
        back_populates="service",
        order_by="Incident.opened_at.desc()",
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
    __table_args__ = (
        # ---- Slug uniqueness, scoped to LIVE rows only ---------------------
        #
        # THE SOFT-DELETE TRAP, and almost everyone hits it:
        #
        # With a plain UNIQUE(slug), soft-deleting checkout-api leaves the row
        # in the table. Creating a NEW checkout-api then fails with a
        # duplicate-key error pointing at a row the user cannot see and
        # believes they deleted. It looks like a database bug and is
        # impossible to explain.
        #
        # A PARTIAL unique index — one with a WHERE clause — fixes it. The
        # index only contains rows where deleted_at IS NULL, so deleted rows
        # simply are not in it and cannot collide.
        #
        #   CREATE UNIQUE INDEX uq_services_slug_active ON services (slug)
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
            "uq_services_slug_active",
            "slug",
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
        # Resolves to: ix_services_status_criticality
        Index(None, "status", "criticality"),
        # "What does my team run?"
        # Resolves to: ix_services_team
        Index(None, "team"),
        # EVERY list query filters on deleted_at. Indexing it partially — only
        # the live rows — keeps the index tiny, because in a healthy system
        # the overwhelming majority of rows are alive.
        Index(
            "ix_services_alive",
            "id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    def __repr__(self) -> str:
        """Developer-facing representation. Shows identity, never bulk data.

        Appears in logs, debugger views and test failures. Keep it short and
        make sure it can never leak sensitive fields.
        """
        return (
            f"<Service id={self.id} slug={self.slug!r} "
            f"status={self.status.value!r}>"
        )
