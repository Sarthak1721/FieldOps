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


class BusinessRuleError(FieldOpsError):
    """An operation is forbidden by a domain rule.

    Example: an asset cannot be marked DECOMMISSIONED while it still has an
    open critical inspection. Nothing about the request is malformed and
    nothing conflicts on uniqueness — the domain simply forbids it.

    Maps to 422: the server understood the request and the syntax is fine,
    but it cannot be processed.
    """
