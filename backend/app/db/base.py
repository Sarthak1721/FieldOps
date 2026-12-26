"""The declarative Base every ORM model inherits from.

This lives in its own tiny module on purpose. `Base` must be importable
without importing any model, otherwise you get circular imports the moment
two models reference each other.
"""

from datetime import datetime

from sqlalchemy import DateTime, MetaData, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# ---------------------------------------------------------------------------
# Naming convention for database CONSTRAINTS and INDEXES.
#
# Why bother? Because if you don't name them, Postgres invents names, and
# Alembic autogenerate then produces migrations full of unpredictable
# identifiers like `ix_service_name_a3f2b1`. Worse, DROPPING an unnamed
# constraint in a later migration becomes guesswork.
#
# Setting this ONCE, before you have any tables, makes every constraint name
# deterministic and identical across every environment. Retrofitting it onto
# a live database is a genuinely miserable job. This is the single highest
# value four lines of SQLAlchemy config there is.
#
#   ix_  index          -> ix_services_status_criticality
#   uq_  unique         -> uq_services_tag
#   ck_  check          -> ck_services_service_status
#   fk_  foreign key    -> fk_incidents_service_id_services
#   pk_  primary key    -> pk_services
#
# NOTE the %(column_0_N_name)s token, which is doing real work.
#
# The obvious template is %(column_0_label)s — and it is what most tutorials
# use. But as the name says, it only sees column ZERO. A composite index on
# (status, criticality) would be named `ix_services_status`, silently dropping
# the second column from its own name. Two different composite indexes
# starting with the same column would then COLLIDE.
#
# %(column_0_N_name)s expands to every column joined by underscores, so
# composite constraints name themselves correctly and you never have to pass
# a name by hand. Verified:
#
#   given a composite index on (status, criticality):
#     ix_%(column_0_label)s            -> ix_services_status
#     ix_%(table_name)s_%(column_0_N_name)s
#                                      -> ix_services_status_criticality
#
# For single-column constraints both templates produce identical names, so
# this is strictly better with no downside.
# ---------------------------------------------------------------------------
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Root of the ORM class hierarchy.

    DeclarativeBase is the SQLAlchemy 2.0 style. Older tutorials use
    `Base = declarative_base()` — that is the 1.x API and it does not give
    you the typed `Mapped[...]` annotations we rely on below.

    Every subclass gets registered in `Base.metadata`, which is the
    in-memory catalogue of your whole schema. Alembic diffs that catalogue
    against the real database to generate migrations.
    """

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    """Adds created_at / updated_at to any model that inherits it.

    A MIXIN, not a base class — it is not a table itself. Composition over
    inheritance: a model can pick up timestamps without being forced into a
    deeper class hierarchy.

    Why every table wants these: "when did this row appear?" and "when did
    it last change?" are the first two questions asked in every single
    production incident. Adding them later means backfilling NULLs forever.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        # server_default => the DATABASE fills this in, not Python.
        # That matters because rows can also be inserted by a migration,
        # a bulk COPY, or a DBA at a psql prompt — none of which run your
        # Python code. Put the guarantee where the data lives.
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        # onupdate is applied by SQLAlchemy on ORM updates. A database
        # TRIGGER would be stricter (it also catches raw SQL updates); we
        # trade that for simplicity and revisit it if it ever matters.
        onupdate=func.now(),
        nullable=False,
    )

    # NOTE: DateTime(timezone=True) => Postgres TIMESTAMPTZ, which stores an
    # absolute instant in UTC. NEVER use a naive timestamp for events. The
    # day your app runs in two regions, or the day the clocks change, naive
    # timestamps become unrecoverable ambiguity.
