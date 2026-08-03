"""Revoked token records — the answer to "how do you log out of a JWT?"

THE PROBLEM

A JWT is stateless by design: the server does not store it, so it cannot
un-issue it. A token is valid until its `exp` passes, and nothing you do on
the server changes that. "Log out" therefore has no natural implementation —
which is why so many APIs implement it as "the client deletes the token and
we hope", and why that is not good enough when a laptop is stolen.

THE TRADE

Any real revocation means giving up some statelessness: the server must
consult SOMETHING on each check. The design question is only how expensive
that something is, and how often you have to consult it.

We use two mechanisms with deliberately different costs:

  1. THIS TABLE — a denylist keyed on the token's `jti`, checked ONLY at
     /auth/refresh. One extra indexed read on a rarely-hit endpoint. Revokes
     one session.

  2. users.token_version — an integer embedded in every token as a `ver`
     claim and compared on EVERY request. Free, because get_current_user
     already reads the user row. Bumping it revokes every token for that user
     instantly. See app/models/user.py.

Mechanism 1 cannot revoke an access token (we do not want a database read per
request keyed on jti). Mechanism 2 can, and costs nothing extra — but it is
all-or-nothing per user. Together they cover "log out this device" and "log
out everywhere", which is exactly what users expect those two buttons to do.
"""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RevokedToken(Base):
    """One revoked token, identified by its `jti` claim.

    Deliberately does NOT use TimestampMixin. This table is append-only and
    machine-written; `updated_at` would never change and would just be dead
    weight on a table that grows with every logout.
    """

    __tablename__ = "revoked_tokens"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    # The `jti` claim: a UUID minted per token in create_token(). This is why
    # jti was added in Phase 4A before anything used it — it cannot be added
    # retroactively to tokens already issued.
    jti: Mapped[str] = mapped_column(String(64), nullable=False)

    # The revoked token's own expiry.
    #
    # THIS COLUMN IS WHAT KEEPS THE TABLE FROM GROWING FOREVER. Once a token
    # has expired it is rejected by signature validation anyway, so its
    # denylist row is dead weight. A periodic job deletes rows past this
    # timestamp. Without it, a denylist becomes an ever-growing table on the
    # hot path of your auth system — a slow-motion outage.
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    revoked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        # UNIQUE, not just indexed: revoking the same token twice must not
        # create two rows, and the lookup on every refresh must be an index
        # hit rather than a scan.
        Index("uq_revoked_tokens_jti", "jti", unique=True),
        # Supports the cleanup job's `DELETE WHERE expires_at < now()`.
        Index(None, "expires_at"),
    )

    def __repr__(self) -> str:
        return f"<RevokedToken jti={self.jti!r}>"
