"""Domain exceptions.

WHY THESE EXIST — the single most common layering violation in FastAPI is
this, in a service:

    from fastapi import HTTPException
    raise HTTPException(status_code=404, detail="Asset not found")

It works, and it is wrong. HTTPException is a WEB FRAMEWORK class. Importing
it into a service means your business logic now requires FastAPI to run. The
Phase 6 background worker that re-indexes manuals has no HTTP request; the
bulk CSV importer has no HTTP request. Both would either crash or raise an
HTTP error nobody catches.

So services raise DOMAIN exceptions — "this asset does not exist", "that tag
is already taken" — and one place, app/api/errors.py, translates them into
status codes. One mapping, defined once, applied everywhere.

The test for whether you got this right: could you import app.services from a
script with no web server installed? Here, yes.
"""


class FieldOpsError(Exception):
    """Base class for every error this application raises deliberately.

    Having a common base means the error handler can catch one type, and
    means `except FieldOpsError` reliably distinguishes "a rule was broken"
    from "something is actually broken".
    """

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


class NotFoundError(FieldOpsError):
    """A requested resource does not exist.

    Carries the resource type and identifier separately rather than only a
    formatted string, so the error handler can build a structured response
    and logs can be filtered by resource type.
    """

    def __init__(self, resource: str, identifier: object) -> None:
        self.resource = resource
        self.identifier = identifier
        super().__init__(f"{resource} '{identifier}' was not found")


class ConflictError(FieldOpsError):
    """The request is valid but conflicts with existing state.

    Creating an asset with a tag that already exists, for example. This is
    NOT a validation error: the payload is well-formed and every field is
    individually legal. It is the CURRENT STATE OF THE WORLD that makes it
    impossible — which is exactly what HTTP 409 means.
    """

    def __init__(self, message: str, *, field: str | None = None) -> None:
        self.field = field
        super().__init__(message)


class AuthenticationError(FieldOpsError):
    """Credentials or token were missing, wrong, expired, or deactivated.

    Maps to 401 UNAUTHORIZED — which, despite the name, means
    "unauthenticated". 403 FORBIDDEN is the one that means "I know who you
    are and you may not do this". The HTTP spec picked confusing names and
    everyone gets them backwards at least once.

    DELIBERATELY CARRIES NO DETAIL ABOUT WHY.

    "No account with that email" and "wrong password" must be
    indistinguishable to a client. Otherwise the login endpoint becomes a
    user-enumeration oracle: an attacker submits addresses and learns which
    ones exist, which is valuable on its own and makes credential stuffing
    far cheaper. The real reason goes to the logs.
    """

    def __init__(self, message: str = "Could not validate credentials.") -> None:
        super().__init__(message)


class PermissionDeniedError(FieldOpsError):
    """The caller is authenticated but not allowed to do this.

    Maps to 403 FORBIDDEN. Distinct from AuthenticationError because the
    remedy differs: 401 means "log in", 403 means "logging in again will not
    help — you need a different role".
    """

    def __init__(self, message: str = "You do not have permission to do this.") -> None:
        super().__init__(message)


class ServiceUnavailableError(FieldOpsError):
    """A dependency this feature needs is absent or unreachable. Maps to 503.

    503, not 500. 500 says "we are broken"; 503 says "this is temporarily
    unavailable, and retrying may work" — which is what a missing optional
    integration or a provider outage actually is. Clients back off on 503 and
    page someone on 500.
    """

    def __init__(
        self, message: str = "This service is temporarily unavailable."
    ) -> None:
        super().__init__(message)


class RateLimitedError(FieldOpsError):
    """Too many requests from this caller. Maps to 429.

    429 rather than 403: the caller may well be entitled to do this, just not
    this often. The difference matters to a client — 429 means "wait and
    retry", 403 means "never".
    """

    def __init__(
        self,
        message: str = "Too many attempts. Please try again shortly.",
        *,
        retry_after: int = 60,
    ) -> None:
        self.retry_after = retry_after
        super().__init__(message)


class BusinessRuleError(FieldOpsError):
    """An operation is forbidden by a domain rule.

    Example: an asset cannot be marked DECOMMISSIONED while it still has an
    open critical inspection. Nothing about the request is malformed and
    nothing conflicts on uniqueness — the domain simply forbids it.

    Maps to 422: the server understood the request and the syntax is fine,
    but it cannot be processed.
    """
