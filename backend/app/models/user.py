"""The User model — who may use FieldOps, and what they may do."""

import enum

from sqlalchemy import BigInteger, Boolean, Enum, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class UserRole(str, enum.Enum):
    """What a user is allowed to do.

    Ordered from least to most privileged, which makes the hierarchy
    obvious to a reader even though we compare by identity, not by order.

    Roles, not permissions. A permission model (assets:write, users:manage)
    is more flexible and is what large systems converge on — but it is also
    a lot more machinery, and three roles is enough to teach RBAC properly.
    The upgrade path is real: roles become named bundles of permissions.
    """

    TECHNICIAN = "technician"    # read assets, log inspections
    SUPERVISOR = "supervisor"    # + create, edit and decommission assets
    ADMIN = "admin"              # + manage users


def _role_column() -> Enum:
    """VARCHAR + CHECK, matching the approach used for asset enums.

    Same reasoning: a native Postgres ENUM cannot have a value removed
    without recreating the type and rewriting every column that uses it.
    Roles change more often than most people expect.
    """
    return Enum(
        UserRole,
        name="user_role",
        native_enum=False,
        create_constraint=True,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class User(Base, TimestampMixin):
    """An account that can authenticate against the API."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    # Email is the login identifier. Stored lowercase — normalised at the
    # schema boundary — because "Sam@x.com" and "sam@x.com" are the same
    # mailbox, and treating them as two accounts is both a support burden
    # and an account-takeover vector.
    email: Mapped[str] = mapped_column(String(320), nullable=False)

    full_name: Mapped[str] = mapped_column(String(200), nullable=False)

    # THE HASH, NEVER THE PASSWORD.
    #
    # The column name says `password_hash` deliberately: a column called
    # `password` invites someone to write the plaintext into it, and code
    # review is a weak defence against a name that misleads.
    #
    # 60 chars is bcrypt's fixed output length; String(128) leaves room to
    # migrate to argon2 later without another migration.
    #
    # This field must never appear in a response schema. UserRead omits it,
    # which is the enforcement — see the note there.
    password_hash: Mapped[str] = mapped_column(String(128), nullable=False)

    role: Mapped[UserRole] = mapped_column(
        _role_column(),
        nullable=False,
        default=UserRole.TECHNICIAN,
        server_default=UserRole.TECHNICIAN.value,
    )

    # Deactivation instead of deletion. Disabling an account must be
    # instant and must not destroy the audit trail of what that person did —
    # which, for an industrial inspection system, is the whole point.
    #
    # Checked on EVERY authenticated request, not only at login: otherwise a
    # user you deactivated keeps working until their access token expires.
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )

    # "LOG OUT EVERYWHERE", implemented in one integer.
    #
    # Every token this user is issued embeds the current value as a `ver`
    # claim. get_current_user compares the claim to this column and rejects
    # any mismatch, so bumping this number invalidates every token that user
    # holds — instantly, on every device, including access tokens that have
    # not expired.
    #
    # THE COST IS ZERO, and that is the interesting part. Checking it needs
    # the user row, which get_current_user already loads on every request in
    # order to honour is_active. A design decision made in Phase 4A for one
    # reason turns out to make immediate revocation free. That is what good
    # layering buys you.
    #
    # Bump this on: logout-everywhere, password change, and any suspicion of
    # compromise.
    token_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        # Unique on email, scoped to active accounts only — the same partial
        # index pattern as assets.tag. It means a deactivated account does
        # not permanently burn its email address.
        Index(
            "uq_users_email_active",
            "email",
            unique=True,
            postgresql_where=text("is_active"),
        ),
        # Login looks users up by email on every attempt, including failed
        # ones, so this path must not be a sequential scan.
        Index(None, "email"),
    )

    def __repr__(self) -> str:
        """Identity only. NEVER include password_hash.

        __repr__ output lands in logs, debuggers, Sentry payloads and test
        failure messages. A hash is not a password, but publishing it hands
        an attacker something to grind offline at their leisure.
        """
        return f"<User id={self.id} email={self.email!r} role={self.role.value!r}>"
