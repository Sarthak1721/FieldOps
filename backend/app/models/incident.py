"""The Incident model — something broke, and somebody has to fix it.

Unlike a service, which just exists, an incident has a LIFE: it is opened,
somebody picks it up, and it gets resolved. The columns here are that story,
in order, and answer the four questions every incident review asks: when did
it start, who took it, when was it over, and what fixed it?

There are TWO WAYS IT CAN BEGIN: somebody notices and opens it, or a monitoring
system sends an alert. And an alert can also end it, as long as nobody has
picked it up. See app/services/alert.py.
"""

import enum
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.service import Service
from app.models.user import User


class IncidentSeverity(str, enum.Enum):
    """How bad is it?

    Two levels, because there are two reactions. CRITICAL means users are
    affected and the service counts as down. WARNING means something is wrong
    and needs looking at, but it still works. A five-level scale mostly
    produces arguments about whether this one is a 2 or a 3.
    """

    WARNING = "warning"
    CRITICAL = "critical"


class IncidentStatus(str, enum.Enum):
    """Where the incident is in its life.

        OPEN  ──▶  ACKNOWLEDGED  ──▶  RESOLVED   (terminal)
          └──────────────────────────────▲

    ACKNOWLEDGED is the state people leave out, and the one that matters most
    at 3 a.m. "Somebody has this" is what stops four people from restarting
    the same database, or all four assuming that another one will.

    RESOLVED is terminal. If the problem comes back it is a new incident,
    because it has its own start, its own cause and its own fix.
    """

    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


def _enum_column(enum_class: type[enum.Enum], name: str) -> Enum:
    """VARCHAR + CHECK. See app/models/service.py for the reasoning."""
    return Enum(
        enum_class,
        name=name,
        native_enum=False,
        create_constraint=True,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class Incident(Base, TimestampMixin):
    """One problem with one service."""

    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    # --- What broke ---------------------------------------------------------
    #
    # ondelete="RESTRICT", and the choice matters more than it looks. Postgres
    # offers four behaviours when the referenced row is deleted:
    #
    #   CASCADE     delete this row too. Destroys the incident history along
    #               with the service — and with it the answer to "how did we
    #               fix this last time?".
    #   SET NULL    keep the row, forget which service it was about. An
    #               orphaned incident is worse than useless: it is data you
    #               cannot interpret and cannot delete with confidence.
    #   NO ACTION   the default; effectively RESTRICT but deferrable.
    #   RESTRICT    refuse the delete. The database says no.
    #
    # RESTRICT is right here because services are SOFT-deleted. A soft delete
    # updates a column and never triggers this at all, so in normal operation
    # the constraint is invisible. It exists to stop someone at a psql prompt
    # hard-deleting a service and silently taking its history with it.
    service_id: Mapped[int] = mapped_column(
        ForeignKey("services.id", ondelete="RESTRICT", name="fk_incidents_service"),
        nullable=False,
    )

    # One line, because this is what people read in a list at 3 a.m.
    title: Mapped[str] = mapped_column(String(200), nullable=False)

    # What was seen: the error message, the graph, who reported it.
    description: Mapped[str | None] = mapped_column(Text)

    severity: Mapped[IncidentSeverity] = mapped_column(
        _enum_column(IncidentSeverity, "incident_severity"), nullable=False
    )
    status: Mapped[IncidentStatus] = mapped_column(
        _enum_column(IncidentStatus, "incident_status"),
        nullable=False,
        default=IncidentStatus.OPEN,
        server_default=IncidentStatus.OPEN.value,
    )

    # --- Opened -------------------------------------------------------------
    # WHEN IT STARTED, which is NOT created_at.
    #
    # The site goes down at 02:10 and somebody writes it up at 02:25.
    # created_at is 02:25; opened_at is 02:10. Measure "how long were we down"
    # from the wrong one and every number you report afterwards is flattering
    # and false.
    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    # RESTRICT on people too: deleting a user must not erase the record of
    # what they did. Users are deactivated, never deleted, which is exactly
    # why is_active exists on that table.
    #
    # NULL if an alert opened it.
    opened_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_incidents_opened_by")
    )

    # WHICH ALERTS THIS INCIDENT IS ABOUT. NULL if a person opened it.
    #
    # A monitoring system says something about the same problem many times, and
    # gives all of it the same name. That is how the second message finds the
    # incident that the first one opened. Stored as a hash, because that name
    # can be of any length and an index entry cannot.
    alert_group: Mapped[str | None] = mapped_column(String(64))

    # When the last of them stopped. NULL while one is still firing. That is
    # good news and not the end: whoever is working on it may have restarted
    # something, and knows better than an alert whether it will last.
    alert_stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # --- Acknowledged -------------------------------------------------------
    # NULL until somebody takes it, and it can STAY null: a two-minute fix is
    # often resolved without anyone stopping to press "acknowledge" first.
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "users.id", ondelete="RESTRICT", name="fk_incidents_acknowledged_by"
        )
    )

    # --- Resolved -----------------------------------------------------------
    # By nobody, if the alert stopped before anybody had picked it up.
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_incidents_resolved_by")
    )

    # WHAT FIXED IT, and the most valuable column in the table. Everything
    # above describes a bad night. This is the part that makes the next one
    # shorter, so an incident cannot be resolved without it.
    resolution: Mapped[str | None] = mapped_column(Text)

    # --- Relationships ------------------------------------------------------
    #
    # lazy="raise" IS THE MOST IMPORTANT SETTING IN THIS FILE.
    #
    # By default SQLAlchemy lazy-loads: touching `incident.service` silently
    # fires a SELECT. That is where the N+1 problem comes from — loop over 50
    # incidents, touch .service on each, and you have quietly issued 51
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
    #
    # THREE relationships to the same table, so each has to say which foreign
    # key it means. Without foreign_keys SQLAlchemy refuses to guess.
    service: Mapped[Service] = relationship(lazy="raise", back_populates="incidents")
    opened_by: Mapped[User | None] = relationship(
        lazy="raise", foreign_keys=[opened_by_id]
    )
    acknowledged_by: Mapped[User | None] = relationship(
        lazy="raise", foreign_keys=[acknowledged_by_id]
    )
    resolved_by: Mapped[User | None] = relationship(
        lazy="raise", foreign_keys=[resolved_by_id]
    )

    __table_args__ = (
        # THE STORY HAS TO MAKE SENSE, AND THE DATABASE CHECKS IT.
        #
        # The service layer already sets these columns together. These rules
        # are for everything that does not go through it: a script, a bulk
        # import, someone fixing data at a psql prompt. A "resolved" incident
        # that nobody resolved is a lie the reports would happily repeat.
        CheckConstraint(
            "(opened_by_id IS NULL) <> (alert_group IS NULL)",
            name="opened_by_person_or_alert",
        ),
        CheckConstraint(
            "status <> 'acknowledged' OR "
            "(acknowledged_at IS NOT NULL AND acknowledged_by_id IS NOT NULL)",
            name="acknowledged_has_owner",
        ),
        CheckConstraint(
            "(status = 'resolved') = (resolved_at IS NOT NULL) AND "
            "(status = 'resolved') = (resolution IS NOT NULL) AND "
            "(status = 'resolved' OR resolved_by_id IS NULL)",
            name="resolved_has_details",
        ),
        CheckConstraint(
            "status <> 'resolved' OR resolved_by_id IS NOT NULL "
            "OR alert_stopped_at IS NOT NULL",
            name="resolved_by_person_or_alert",
        ),
        CheckConstraint(
            "alert_stopped_at IS NULL OR alert_group IS NOT NULL",
            name="only_alerts_stop",
        ),
        # EVERY FOREIGN KEY NEEDS AN INDEX ON THE REFERENCING SIDE, and
        # Postgres does NOT create one for you — it indexes the primary key it
        # points at, not the column pointing.
        #
        # Composite, with opened_at DESC, because the real query is "the most
        # recent incidents for this service". Postgres can then satisfy the
        # filter AND the sort from one index, with no sort step.
        Index(
            "ix_incidents_service_id_opened_at",
            "service_id",
            text("opened_at DESC"),
        ),
        # The home page: "what is broken right now, across everything?"
        #
        # PARTIAL, and this is where that pays off most. After a year there
        # are thousands of resolved incidents and perhaps three open ones.
        # This index only ever contains the three.
        Index(
            "ix_incidents_unresolved",
            text("opened_at DESC"),
            postgresql_where=text("status <> 'resolved'"),
        ),
        # ONE UNRESOLVED INCIDENT PER GROUP OF ALERTS. Also what a new message
        # is looked up with.
        #
        # AlertService makes sure of it by locking the service. This is what
        # still holds if somebody changes that code and forgets why: two rows
        # for one problem are refused, instead of two people being sent after
        # it. Resolved ones do not count, because a problem may come back.
        Index(
            "uq_incidents_unresolved_alert_group",
            "service_id",
            "alert_group",
            unique=True,
            postgresql_where=text("status <> 'resolved'"),
        ),
        Index(None, "opened_by_id"),
        Index(None, "acknowledged_by_id"),
        Index(None, "resolved_by_id"),
    )

    @property
    def is_resolved(self) -> bool:
        return self.status is IncidentStatus.RESOLVED

    def __repr__(self) -> str:
        return (
            f"<Incident id={self.id} service_id={self.service_id} "
            f"severity={self.severity.value!r} status={self.status.value!r}>"
        )
