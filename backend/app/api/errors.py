"""Translation layer: domain exceptions -> HTTP responses.

This is the ONLY module that knows both vocabularies. Services speak in
domain terms ("that service does not exist"); this file decides that means 404.

Registering handlers centrally also guarantees a CONSISTENT error body across
every endpoint. Nothing annoys an API consumer more than {"detail": ...} on
one route and {"error": {...}} on another.
"""

import logging
from typing import Any

import asyncpg
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.core.exceptions import (
    AuthenticationError,
    BusinessRuleError,
    ConflictError,
    FieldOpsError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ServiceUnavailableError,
)

logger = logging.getLogger(__name__)


def _error_body(
    code: str, message: str, details: Any | None = None
) -> dict[str, Any]:
    """One error shape for the entire API.

    `code` is a stable, machine-readable string. Clients should branch on it,
    never on `message` — messages get reworded, translated, and improved, and
    any client parsing them breaks when you do.
    """
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return body


async def not_found_handler(request: Request, exc: NotFoundError) -> JSONResponse:
    """404 NOT FOUND."""
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content=_error_body(
            "not_found",
            exc.message,
            {"resource": exc.resource, "identifier": str(exc.identifier)},
        ),
    )


async def conflict_handler(request: Request, exc: ConflictError) -> JSONResponse:
    """409 CONFLICT.

    Not 400. The payload is well-formed and every field is individually
    valid — it is the current state of the database that makes it
    impossible. 409 tells the client "retrying identically will not help,
    but changing this one field will", which 400 does not.
    """
    details = {"field": exc.field} if exc.field else None
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content=_error_body("conflict", exc.message, details),
    )


async def authentication_handler(
    request: Request, exc: AuthenticationError
) -> JSONResponse:
    """401 UNAUTHORIZED — despite the name, this means UNAUTHENTICATED.

    The WWW-Authenticate header is required by RFC 7235 for a 401 and tells
    the client which scheme to use. Browsers and HTTP libraries look for it;
    omitting it is a spec violation almost everyone commits.

    The body says only "could not validate credentials", never which part
    failed. See AuthenticationError for why.
    """
    return JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content=_error_body("unauthenticated", exc.message),
        headers={"WWW-Authenticate": "Bearer"},
    )


async def permission_denied_handler(
    request: Request, exc: PermissionDeniedError
) -> JSONResponse:
    """403 FORBIDDEN — authenticated, but not allowed.

    401 vs 403 is the pair interviewers ask about: 401 means "who are you?",
    403 means "I know who you are, and no". Retrying with the same
    credentials fixes a 401 after logging in; it will never fix a 403.
    """
    return JSONResponse(
        status_code=status.HTTP_403_FORBIDDEN,
        content=_error_body("permission_denied", exc.message),
    )


async def service_unavailable_handler(
    request: Request, exc: ServiceUnavailableError
) -> JSONResponse:
    """503 SERVICE UNAVAILABLE."""
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=_error_body("service_unavailable", exc.message),
    )


async def rate_limited_handler(
    request: Request, exc: RateLimitedError
) -> JSONResponse:
    """429 TOO MANY REQUESTS.

    `Retry-After` is part of the contract (RFC 6585) and tells a
    well-behaved client exactly how long to wait. Omitting it invites
    clients to retry immediately in a tight loop, which makes the overload
    the limit exists to prevent.
    """
    return JSONResponse(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content=_error_body("rate_limited", exc.message),
        headers={"Retry-After": str(exc.retry_after)},
    )


async def business_rule_handler(
    request: Request, exc: BusinessRuleError
) -> JSONResponse:
    """422 UNPROCESSABLE ENTITY."""
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content=_error_body("business_rule_violation", exc.message),
    )


async def validation_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """422 for schema validation failures, reshaped into OUR error format.

    FastAPI's default body is {"detail": [...]}, which is different from
    every other error this API returns. Overriding it costs ten lines and
    means a client writes ONE error parser instead of two.
    """
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content=_error_body(
            "validation_error",
            "Request payload failed validation.",
            # jsonable_encoder-safe: errors() can contain non-serialisable
            # objects in the `ctx` key, so we project only what we need.
            [
                {
                    "field": ".".join(str(p) for p in err["loc"][1:]),
                    "message": err["msg"],
                    "type": err["type"],
                }
                for err in exc.errors()
            ],
        ),
    )


async def database_handler(request: Request, exc: DBAPIError) -> JSONResponse:
    """422 for a value that is fine in JSON and impossible in Postgres.

    There are two ways in: a number too big for a BIGINT, as in
    /services/99999999999999999999, and the NUL character, which Postgres text
    cannot hold and which turns up in pasted program output. Both used to be a
    500, which tells the client to try again and us to go looking for a bug.

    HERE, AND NOT IN THE SCHEMAS. A check on every id, offset, search box and
    text field works until somebody adds the next one. The database already
    refuses these itself, so one place to translate its answer covers them all.

    Anything else it objects to is our mistake, and stays a 500.
    """
    # asyncpg's own error, which SQLAlchemy wraps. The first kind is refused by
    # Postgres, the second by the driver before anything is sent.
    cause = getattr(exc.orig, "__cause__", None)
    if not isinstance(cause, asyncpg.DataError | ValueError):
        raise exc

    logger.warning(
        "Refused an unstorable value on %s %s: %s",
        request.method,
        request.url.path,
        type(cause).__name__,
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content=_error_body(
            "validation_error",
            "The request contains a number that is too large, or text with a "
            "character that cannot be stored.",
        ),
    )


async def unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
    """500 for anything we did not anticipate.

    THE SECURITY-CRITICAL ONE. An unhandled exception's message routinely
    contains connection strings, SQL fragments, file paths and internal
    hostnames. Returning that to a client hands an attacker a map of your
    infrastructure.

    So: full traceback to OUR logs, a deliberately useless message to them.
    In non-production we include the exception type, because a developer
    staring at a 500 needs a thread to pull.
    """
    logger.exception(
        "Unhandled exception on %s %s", request.method, request.url.path
    )

    settings = get_settings()
    details = None if settings.is_production else {"exception": type(exc).__name__}

    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=_error_body(
            "internal_error",
            "An unexpected error occurred.",
            details,
        ),
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Wire every handler onto the application.

    ORDER MATTERS. Starlette matches handlers by exact class first, then
    walks the MRO. Registering the FieldOpsError base LAST means a
    NotFoundError still reaches its specific handler; the base acts as a
    safety net for any future subclass someone forgets to register.
    """
    app.add_exception_handler(AuthenticationError, authentication_handler)
    app.add_exception_handler(PermissionDeniedError, permission_denied_handler)
    app.add_exception_handler(RateLimitedError, rate_limited_handler)
    app.add_exception_handler(
        ServiceUnavailableError, service_unavailable_handler
    )
    app.add_exception_handler(NotFoundError, not_found_handler)
    app.add_exception_handler(ConflictError, conflict_handler)
    app.add_exception_handler(BusinessRuleError, business_rule_handler)
    app.add_exception_handler(RequestValidationError, validation_handler)
    app.add_exception_handler(DBAPIError, database_handler)

    # Safety net for unregistered FieldOpsError subclasses -> 422.
    app.add_exception_handler(FieldOpsError, business_rule_handler)

    # Catch-all. Must be registered for `Exception` specifically.
    app.add_exception_handler(Exception, unhandled_handler)
