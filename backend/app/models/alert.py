"""Alerts: how a monitoring system opens an incident without anybody typing.

  alert_keys   one row per service that a monitoring system reports on
  alerts       what it reported, one row per thing that is wrong
"""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.user import User


class AlertKey(Base):
    """What a monitoring system shows to prove that it may open incidents.

    A PERSON SIGNS IN, A PROGRAM CANNOT. Nobody is there to type a password, or
    to fetch a new token every fifteen minutes. So it gets a key that never
    expires, and because of that the key can do exactly one thing: report
    alerts about one service.
    """

    __tablename__ = "alert_keys"

    # ONE KEY PER SERVICE, which is why this is the primary key.
    #
    # The key also says WHICH service an alert is about. Nothing has to be
    # guessed from the labels of an alert, where a typo would mean an incident
    # on the wrong service or on none. And a key that leaks can only make noise
    # about one of them.
    #
    # CASCADE, unlike everywhere else. A key is not history: without its
    # service it opens nothing.
    service_id: Mapped[int] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE", name="fk_alert_keys_service"),
        primary_key=True,
    )

    # ONLY THE HASH, like a password. Whoever gets to read this table cannot
    # use what is in it. It also means that nobody can look a key up again: if
    # it is lost, the only way is a new one.
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    created_by_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT", name="fk_alert_keys_created_by"),
        nullable=False,
    )

    # "IS IT CONNECTED?" is what everybody wants to know after pasting a key
    # into a configuration file. NULL means that nothing has arrived so far.
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_by: Mapped[User] = relationship(lazy="raise")

    __table_args__ = (
        # Every message is looked up by this, so it has to be an index. And two
        # services with the same key could not be told apart.
        Index("uq_alert_keys_key_hash", "key_hash", unique=True),
        Index(None, "created_by_id"),
    )

    def __repr__(self) -> str:
        return f"<AlertKey service_id={self.service_id}>"


class Alert(Base):
    """One thing that is wrong, as the monitoring system sees it.

    AN INCIDENT CAN HAVE MANY. Ten pods that crash for the same reason are ten
    alerts, but they are one problem, and one person fixes all of them.

    No TimestampMixin. The times that matter are when it began and when it
    stopped, and both come from the monitoring system.
    """

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    # CASCADE: a detail of its incident, which means nothing without it.
    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE", name="fk_alerts_incident"),
        nullable=False,
    )

    # A hash of the labels. TWO ALERTS ARE THE SAME IF THEIR LABELS ARE: that is
    # the only identity an alert has, in Prometheus as well.
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    # "KubePodCrashLooping"
    name: Mapped[str] = mapped_column(String(200), nullable=False)

    # What exactly is affected: {"namespace": "shop", "pod": "checkout-7d9f"}.
    #
    # JSONB, because every alert has other labels. A column for each would be a
    # migration whenever somebody writes a new rule.
    labels: Mapped[dict[str, str]] = mapped_column(JSONB, nullable=False)

    description: Mapped[str | None] = mapped_column(Text)

    # Where the monitoring system shows more about it, usually a graph.
    source_url: Mapped[str | None] = mapped_column(String(2000))

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    # NULL while it lasts.
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        # The second message about an alert updates its row instead of adding
        # one, which needs a rule to run into. It also serves the only query
        # there is, "the alerts of this incident", because that column is first.
        Index(
            "uq_alerts_incident_fingerprint", "incident_id", "fingerprint", unique=True
        ),
    )

    def __repr__(self) -> str:
        return f"<Alert id={self.id} name={self.name!r} incident={self.incident_id}>"
