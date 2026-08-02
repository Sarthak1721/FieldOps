"""Schemas for the authentication endpoints."""

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class LoginRequest(BaseModel):
    """Credentials submitted to POST /auth/login.

    Deliberately a JSON body rather than OAuth2's form-encoded
    `username`/`password`. FastAPI ships OAuth2PasswordRequestForm and every
    tutorial uses it, but it forces the field to be called `username` even
    when it is an email, and forces form encoding into an otherwise
    all-JSON API. Consistency for our clients beats matching a spec we are
    not otherwise implementing.
    """

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=1)

    @field_validator("email")
    @classmethod
    def normalise_email(cls, value: str) -> str:
        """Match the normalisation applied at registration.

        If registration lowercases and login does not, a user who signs up
        as "Sam@x.com" can never log in. Normalisation must be applied
        identically on BOTH sides of the comparison.
        """
        return value.strip().lower()


class RefreshRequest(BaseModel):
    """Body of POST /auth/refresh."""

    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=1)


class TokenPair(BaseModel):
    """What a successful login or refresh returns.

    `token_type: "bearer"` follows RFC 6750, which is what tells a client to
    send `Authorization: Bearer <token>`. Including it means generated
    clients and tools like Swagger UI wire themselves up correctly.

    `expires_in` is SECONDS, per the spec — not a timestamp. A client that
    tried to derive expiry by decoding the token would be parsing something
    it should treat as opaque.
    """

    access_token: str = Field(description="Short-lived. Send on every request.")
    refresh_token: str = Field(
        description="Long-lived. Store carefully; used only against /auth/refresh."
    )
    token_type: str = Field(default="bearer")
    expires_in: int = Field(description="Access token lifetime, in seconds.")

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "access_token": "eyJhbGciOiJIUzI1NiIs...",
                    "refresh_token": "eyJhbGciOiJIUzI1NiIs...",
                    "token_type": "bearer",
                    "expires_in": 900,
                }
            ]
        }
    }
