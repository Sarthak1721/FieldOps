"""Alerts: how a monitoring system opens an incident without anybody typing."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, text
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
