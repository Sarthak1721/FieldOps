"""API schemas for users.

The security boundary in this project. Get one field wrong here and you
publish password hashes.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.core.security import BCRYPT_MAX_PASSWORD_BYTES
from app.models.user import UserRole


class UserCreate(BaseModel):
    """Body for creating a user.

    Note `password` (plaintext, validated) exists here and NOWHERE in the
    model, while `password_hash` exists in the model and nowhere here. That
    asymmetry is exactly why schemas and models are separate classes.
    """

    model_config = ConfigDict(extra="forbid")

    # EmailStr does real RFC-flavoured validation, not a regex guess.
    email: EmailStr = Field(description="Login identifier.")
    full_name: str = Field(min_length=1, max_length=200)

    password: str = Field(
        min_length=12,
        max_length=BCRYPT_MAX_PASSWORD_BYTES,
        description="Minimum 12 characters.",
    )

    # Defaults to the LEAST privileged role. Security defaults must fail
    # closed: forget to send this field and you get a technician, never an
    # admin.
    role: UserRole = Field(default=UserRole.TECHNICIAN)

    @field_validator("email")
    @classmethod
    def normalise_email(cls, value: str) -> str:
        """Lowercase and trim.

        "Sam@x.com" and "sam@x.com" are the same mailbox. Storing both as
        distinct accounts is a support burden and an account-takeover vector:
        an attacker registers the casing variant of a real user's address and
        may be treated as them by anything that compares loosely.
        """
        return value.strip().lower()

    @field_validator("password")
    @classmethod
    def reject_overlong_password(cls, value: str) -> str:
        """bcrypt hashes at most 72 BYTES and silently ignores the rest.

        max_length above counts CHARACTERS; a password of emoji or accented
        text can be well under 72 characters and well over 72 bytes. Checking
        the encoded length is the only correct test.

        Truncating silently would mean two different long passwords hash
        identically — which is a real vulnerability, not a curiosity.
        """
        if len(value.encode("utf-8")) > BCRYPT_MAX_PASSWORD_BYTES:
            raise ValueError(
                f"Password must be at most {BCRYPT_MAX_PASSWORD_BYTES} bytes."
            )
        return value


class UserRead(BaseModel):
    """What the API returns for a user.

    THE MOST IMPORTANT ABSENCE IN THIS CODEBASE: there is no
    `password_hash` field, and there never will be.

    Because the route declares response_model=UserRead, FastAPI STRIPS any
    field not listed here — so even a handler that carelessly returns the ORM
    object cannot leak the hash. That is defence in depth: the correct
    behaviour does not depend on every future handler being careful.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    full_name: str
    role: UserRole
    is_active: bool
    created_at: datetime
