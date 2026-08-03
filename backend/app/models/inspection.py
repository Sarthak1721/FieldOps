"""The Inspection model — a record of someone examining an asset.

THE FIRST RELATIONSHIP IN THIS PROJECT, and where several things you have
been told about start to bite: foreign keys, ON DELETE behaviour, lazy
loading, and the N+1 problem.
"""

import enum
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.asset import Asset
from app.models.user import User


class InspectionResult(str, enum.Enum):
    """The outcome of an inspection."""

    PASS = "pass"
    NEEDS_ATTENTION = "needs_attention"
    FAIL = "fail"


def _result_column() -> Enum:
    return Enum(
        InspectionResult,
        name="inspection_result",
        native_enum=False,
        create_constraint=True,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class Inspection(Base, TimestampMixin):
    """One inspection of one asset by one technician."""

    __tablename__ = "inspections"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    # --- Foreign keys -------------------------------------------------------
    #
    # ondelete="RESTRICT" on both, and the choice matters more than it looks.
    # Postgres offers four behaviours when the referenced row is deleted:
    #
    #   CASCADE     delete this row too. Destroys inspection history along
    #               with the asset — exactly what a regulator would object to.
    #   SET NULL    keep the row, forget which asset it belonged to. An
    #               orphaned inspection is worse than useless: it is data you
    #               cannot interpret and cannot delete with confidence.
    #   NO ACTION   the default; effectively RESTRICT but deferrable.
    #   RESTRICT    refuse the delete. The database says no.
    #
    # RESTRICT is right here because assets are SOFT-deleted. A soft delete
    # updates a column and never triggers this at all, so in normal operation
    # the constraint is invisible. It exists to stop someone at a psql prompt
    # hard-deleting an asset and silently taking its entire maintenance
    # history with it.
    #
    # This is the decision deferred in Phase 3, and it is why the answer was
    # deferred rather than guessed: it could not be made sensibly until
    # something actually referenced assets.
    asset_id: Mapped[int] = mapped_column(
        ForeignKey("assets.id", ondelete="RESTRICT", name="fk_inspections_asset"),
        nullable=False,
    )

    # Who performed it. RESTRICT again: deleting a user must not erase the
    # record of work they did. Users are deactivated, never deleted, which is
    # exactly why is_active exists on that table.
    inspector_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_inspections_inspector"),
        nullable=False,
    )

    # --- Data ---------------------------------------------------------------
    # WHEN THE WORK HAPPENED, which is NOT created_at.
    #
    # A technician inspects a pump at 06:00 in a plant with no signal and
    # syncs at 18:00. created_at is 18:00; performed_at is 06:00. Conflating
    # them silently corrupts every maintenance-interval calculation you will
    # ever run. Any domain with offline work needs both.
    performed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    result: Mapped[InspectionResult] = mapped_column(
        _result_column(), nullable=False
    )

    findings: Mapped[str | None] = mapped_column(Text)

    # --- Relationships ------------------------------------------------------
    #
    # lazy="raise" IS THE MOST IMPORTANT SETTING IN THIS FILE.
    #
    # By default SQLAlchemy lazy-loads: touching `inspection.asset` silently
    # fires a SELECT. That is where the N+1 problem comes from — loop over 50
    # inspections, touch .asset on each, and you have quietly issued 51
    # queries instead of 2.
    #
    # lazy="raise" turns that silent query into a LOUD ERROR. You must say
    # what you want loaded, using selectinload() or joinedload(), at the point
    # you build the query. The cost is that you cannot be lazy; the benefit is
    # that an N+1 becomes impossible to write by accident.
    #
    # Under asyncio you get this discipline whether you want it or not — a
    # lazy load with no await raises MissingGreenlet, a far more confusing
    # error than this one. lazy="raise" converts a baffling async failure into
    # a clear instruction.
    asset: Mapped[Asset] = relationship(lazy="raise", back_populates="inspections")
    inspector: Mapped[User] = relationship(lazy="raise")

    __table_args__ = (
        # THE INDEX THAT MATTERS. Every foreign key needs an index on the
        # REFERENCING side, and Postgres does NOT create one for you — it
        # indexes the primary key it points at, not the column pointing.
        #
        # Without this, "inspections for asset 14" is a sequential scan of the
        # whole table, and RESTRICT itself has to scan on every asset delete.
        # Missing FK indexes are one of the most common causes of a database
        # that was fine at 10,000 rows and unusable at 10 million.
        #
        # Composite, with performed_at DESC, because the real query is
        # "the most recent inspections for this asset". Postgres can then
        # satisfy the filter AND the sort from one index, with no sort step.
        Index(
            "ix_inspections_asset_id_performed_at",
            "asset_id",
            text("performed_at DESC"),
        ),
        Index(None, "inspector_id"),
        # Supports "show me everything that failed recently" across all assets.
        Index(
            "ix_inspections_result_performed_at",
            "result",
            text("performed_at DESC"),
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<Inspection id={self.id} asset_id={self.asset_id} "
            f"result={self.result.value!r}>"
        )
