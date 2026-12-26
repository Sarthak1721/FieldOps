"""Shared FastAPI dependencies — the wiring between layers.

Routers do not construct services. Services do not construct repositories.
Each declares what it needs and FastAPI assembles the chain per request:

    get_db  ->  get_service_repository  ->  get_service_catalog  ->  route

That indirection is what makes every layer independently replaceable in a
test. It is also the "D" in SOLID made concrete: high-level code depends on
an abstraction (a Depends marker), not on a constructor call.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    AuthenticationError,
    PermissionDeniedError,
    RateLimitedError,
    ServiceUnavailableError,
)
from app.core.rate_limit import SlidingWindowRateLimiter
from app.db.session import get_db
from app.models.alert import AlertKey
from app.models.user import User, UserRole
from app.repositories.alert import AlertRepository
from app.repositories.guide import GuideRepository
from app.repositories.incident import IncidentRepository
from app.repositories.service import ServiceRepository
from app.repositories.token import RevokedTokenRepository
from app.repositories.user import UserRepository
from app.schemas.sorting import ServiceSortField, SortOrder
from app.services.alert import AlertService
from app.services.auth import AuthService
from app.services.catalog import ServiceCatalog
from app.services.embedding import get_embedding_model
from app.services.guide import GuideService
from app.services.incident import IncidentService
from app.services.llm import LLMClient, LLMUnavailableError, build_llm_client
from app.services.rag import RAGService

logger = logging.getLogger(__name__)

# Named alias so routes read `db: DbSession` instead of repeating the full
# Annotated[...] every time. Purely for readability; identical behaviour.
DbSession = Annotated[AsyncSession, Depends(get_db)]


def get_service_repository(session: DbSession) -> ServiceRepository:
    """Build a repository bound to this request's session."""
    return ServiceRepository(session)


def get_incident_repository(session: DbSession) -> IncidentRepository:
    return IncidentRepository(session)


def get_service_catalog(
    repository: Annotated[ServiceRepository, Depends(get_service_repository)],
    incidents: Annotated[IncidentRepository, Depends(get_incident_repository)],
    session: DbSession,
) -> ServiceCatalog:
    """Build the catalog, bound to this request's repositories and session.

    Every parameter resolves to the SAME session object, because FastAPI
    caches each dependency per request by default. That matters enormously: if
    the repositories and the catalog held different sessions, the catalog
    would commit a transaction that did not contain the repositories' writes.
    """
    return ServiceCatalog(repository, incidents, session)


ServiceCatalogDep = Annotated[ServiceCatalog, Depends(get_service_catalog)]


def get_incident_service(
    repository: Annotated[IncidentRepository, Depends(get_incident_repository)],
    services: Annotated[ServiceRepository, Depends(get_service_repository)],
    session: DbSession,
) -> IncidentService:
    """Wire business rules that need TWO repositories.

    Sharing one session is essential rather than incidental here: it is what
    lets "resolve the incident" and "mark its service healthy" be a single
    transaction.
    """
    return IncidentService(repository, services, session)


IncidentServiceDep = Annotated[IncidentService, Depends(get_incident_service)]

#: Routes occasionally need settings directly (upload size limits).
SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_guide_repository(session: DbSession) -> GuideRepository:
    return GuideRepository(session)


def get_alert_repository(session: DbSession) -> AlertRepository:
    return AlertRepository(session)


def get_alert_service(
    repository: Annotated[AlertRepository, Depends(get_alert_repository)],
    incidents: Annotated[IncidentRepository, Depends(get_incident_repository)],
    services: Annotated[ServiceRepository, Depends(get_service_repository)],
    guides: Annotated[GuideRepository, Depends(get_guide_repository)],
    session: DbSession,
) -> AlertService:
    return AlertService(repository, incidents, services, guides, session)


AlertServiceDep = Annotated[AlertService, Depends(get_alert_service)]


def get_guide_service(
    repository: Annotated[GuideRepository, Depends(get_guide_repository)],
    services: Annotated[ServiceRepository, Depends(get_service_repository)],
    session: DbSession,
    settings: SettingsDep,
) -> GuideService:
    """The embedding model is fetched via its own lru_cache, not injected.

    It is a PROCESS-level singleton holding ~100MB of loaded weights, not a
    per-request object — so it does not belong in the request-scoped
    dependency graph. Tests override the model on the service instance
    directly, which is simpler than threading a fake through FastAPI.
    """
    return GuideService(
        repository, services, get_embedding_model(), session, settings
    )


GuideServiceDep = Annotated[GuideService, Depends(get_guide_service)]


@lru_cache
def _cached_llm_client() -> LLMClient:
    """One client per process, whichever provider is configured.

    It holds an HTTP connection pool, so building one per request would open
    a new pool on every question."""
    return build_llm_client(get_settings())


def get_llm_client() -> LLMClient:
    """Resolve the LLM client, or 503.

    NOT constructed at import time. The application must start, and every
    non-LLM endpoint must work, with no API key configured — a missing
    optional integration is a degraded feature, never a dead process.
    """
    settings = get_settings()
    if not settings.llm_enabled:
        raise ServiceUnavailableError(
            "The answer service is not configured on this deployment."
        )
    # LLMUnavailableError now subclasses ServiceUnavailableError, so this
    # would reach the 503 handler regardless. Kept because it is the explicit
    # statement of intent at the construction boundary — and because the
    # CALL-time path has no such statement and relied on that inheritance
    # alone, which is exactly the bug that made runtime failures 500s.
    try:
        return _cached_llm_client()
    except LLMUnavailableError as exc:
        raise ServiceUnavailableError(str(exc)) from exc


def get_rag_service(
    guides: GuideServiceDep,
    llm: Annotated[LLMClient, Depends(get_llm_client)],
    settings: SettingsDep,
) -> RAGService:
    return RAGService(guides, llm, settings)


RAGServiceDep = Annotated[RAGService, Depends(get_rag_service)]


class PaginationParams:
    """Validated `limit` and `offset` query parameters.

    A class used as a dependency: FastAPI inspects __init__ and turns its
    parameters into query parameters, with validation attached.

    WHY THE HARD CEILING ON limit: without `le=100`, a client can send
    ?limit=10000000 and ask your database to materialise the entire table
    into memory. That is a denial-of-service vector that costs one line to
    close. EVERY paginated endpoint needs a maximum page size.
    """

    def __init__(
        self,
        limit: Annotated[
            int,
            Query(ge=1, le=100, description="Rows per page (max 100)."),
        ] = 20,
        offset: Annotated[
            int,
            Query(ge=0, description="Rows to skip."),
        ] = 0,
    ) -> None:
        self.limit = limit
        self.offset = offset


PaginationDep = Annotated[PaginationParams, Depends()]


class SortParams:
    """Validated `sort_by` and `sort_order` query parameters.

    Both are Enums, so FastAPI rejects anything outside the allowlist with a
    422 before our code runs. That is what makes ORDER BY injection
    unexpressible — see app/schemas/sorting.py for why an allowlist is the
    only defence available in an ORDER BY position.
    """

    def __init__(
        self,
        sort_by: Annotated[
            ServiceSortField, Query(description="Column to sort by.")
        ] = ServiceSortField.CREATED_AT,
        sort_order: Annotated[
            SortOrder, Query(description="Sort direction.")
        ] = SortOrder.DESC,
    ) -> None:
        self.sort_by = sort_by
        self.sort_order = sort_order


SortDep = Annotated[SortParams, Depends()]


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

def get_user_repository(session: DbSession) -> UserRepository:
    return UserRepository(session)


def get_revoked_token_repository(session: DbSession) -> RevokedTokenRepository:
    return RevokedTokenRepository(session)


def get_auth_service(
    repository: Annotated[UserRepository, Depends(get_user_repository)],
    revoked_tokens: Annotated[
        RevokedTokenRepository, Depends(get_revoked_token_repository)
    ],
    session: DbSession,
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthService:
    return AuthService(repository, revoked_tokens, session, settings)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]

# HTTPBearer parses `Authorization: Bearer <token>` and nothing else.
#
# auto_error=False so a MISSING header reaches our code as None instead of
# HTTPBearer raising its own 403 with its own body shape. We want every auth
# failure to produce the same 401 envelope as every other error in this API —
# and 403 would be the wrong code anyway, since a missing token means
# unauthenticated, not forbidden.
_bearer_scheme = HTTPBearer(auto_error=False, description="Access token.")


async def get_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)
    ],
    auth_service: AuthServiceDep,
) -> User:
    """Resolve the caller from their bearer token, or raise 401.

    THE DEPENDENCY EVERYTHING ELSE COMPOSES WITH.

    A route that declares `user: CurrentUser` is guaranteed an
    authenticated, ACTIVE user — or it never runs. There is no `if user is
    None` to forget, because the alternative to having a user is the handler
    not executing at all. That is the difference between a check and a
    guarantee.

    This is also the concrete answer to "why does FastAPI cache dependencies
    per request?". This function performs a database read. Three separate
    dependencies asking for the current user in one request would otherwise
    be three round trips; caching makes it one.
    """
    if credentials is None:
        raise AuthenticationError("Not authenticated.")

    return await auth_service.resolve_access_token(credentials.credentials)


#: Use this in route signatures: `user: CurrentUser`.
CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_alert_sender(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)
    ],
    alerts: AlertServiceDep,
) -> AlertKey:
    """Which service does this monitoring system report on? Or 401.

    Same header as for a person and a completely different thing. A key gets
    nobody into the rest of the API, and an access token does not get in here.
    """
    if credentials is None:
        raise AuthenticationError("Not authenticated.")
    return await alerts.identify(credentials.credentials)


AlertSender = Annotated[AlertKey, Depends(get_alert_sender)]


# ---------------------------------------------------------------------------
# Authorization
# ---------------------------------------------------------------------------

def require_role(*allowed: UserRole) -> Callable[[User], User]:
    """Build a dependency that admits only the listed roles.

    A DEPENDENCY FACTORY: it returns a function, and that function is what
    FastAPI injects. This is how you parameterise a dependency, since
    Depends() takes a callable and gives you no way to pass arguments to it.

    Used as:

        @router.post("", dependencies=[Depends(require_role(UserRole.ADMIN))])

    or, when the handler also needs the user:

        user: Annotated[User, Depends(require_role(UserRole.ADMIN))]

    WHY A FACTORY AND NOT `if user.role != ...` IN THE HANDLER:
      * the requirement appears in the SIGNATURE, so it is visible in the
        OpenAPI schema and in code review, not buried in a function body,
      * it cannot be forgotten halfway down a handler that returns early,
      * it runs BEFORE the handler, so an unauthorised caller never reaches
        the code that loads data.

    ROLES ARE LISTED EXPLICITLY, never compared by ordering. Writing
    `if user.role >= UserRole.LEAD` looks tidy and breaks the moment
    someone inserts a role in the middle of the enum — silently granting or
    revoking access with no code change at the call site.
    """
    allowed_set = frozenset(allowed)

    def dependency(user: CurrentUser) -> User:
        if user.role not in allowed_set:
            # Logged with both what they have and what was needed. "Access
            # denied" with no detail is useless during an incident.
            logger.warning(
                "Denied user id=%s role=%s; requires one of %s",
                user.id,
                user.role.value,
                sorted(r.value for r in allowed_set),
            )
            raise PermissionDeniedError(
                "This action requires one of: "
                + ", ".join(sorted(r.value for r in allowed_set))
                + "."
            )
        return user

    return dependency


# Named aliases so route signatures read as intentions rather than as
# permission arithmetic. Note each one lists every role that qualifies —
# there is no implicit "and above".
CurrentAdmin = Annotated[User, Depends(require_role(UserRole.ADMIN))]

CurrentLead = Annotated[
    User, Depends(require_role(UserRole.LEAD, UserRole.ADMIN))
]

AnyAuthenticatedUser = Annotated[
    User,
    Depends(
        require_role(UserRole.ENGINEER, UserRole.LEAD, UserRole.ADMIN)
    ),
]


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------

#: Five attempts per minute per client address.
#:
#: Deliberately generous enough that a real person fumbling their password is
#: never blocked, and tight enough that online brute force is hopeless. The
#: attacker's realistic move against a rate limit is to go offline with a
#: stolen hash instead — which is what the bcrypt cost factor is for. The two
#: controls cover different halves of the same problem.
_login_limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=60.0)


def get_login_limiter() -> SlidingWindowRateLimiter:
    """Exposed as a dependency so tests can reset it between cases."""
    return _login_limiter


def rate_limit_login(
    request: Request,
    limiter: Annotated[SlidingWindowRateLimiter, Depends(get_login_limiter)],
) -> str:
    """Throttle login attempts by client address.

    KEYED ON IP, WHICH IS AN IMPERFECT CHOICE and worth naming:
      * everyone behind one corporate NAT shares a key, so a busy office can
        throttle itself,
      * an attacker with a botnet has as many keys as they have hosts.

    Keying on the submitted EMAIL instead has the opposite failure: an
    attacker can lock a specific victim out of their own account by
    deliberately failing their login — a denial-of-service disguised as a
    security control. Real systems key on both, with different limits.

    `request.client.host` is the socket peer. Behind a reverse proxy that is
    the PROXY's address, and every user shares one key. Trusting
    X-Forwarded-For instead is worse — a client can set that header to
    anything — so it is only safe once your proxy is configured to overwrite
    it. Fixed properly in the deployment phase; noted here so it is a known
    limitation rather than a surprise.
    """
    client = request.client.host if request.client else "unknown"
    key = f"login:{client}"

    if not limiter.check(key):
        logger.warning("Rate limit exceeded for login from %s", client)
        raise RateLimitedError()

    # RETURNS THE KEY so the route can clear it after a SUCCESSFUL login.
    #
    # This was a real bug: the limiter's own docstring promised
    # reset-on-success and nothing ever called it. The counter therefore
    # included successful logins, so a user who mistyped twice, got it right,
    # then signed in on a second device was four attempts into a five-attempt
    # budget — and a shared office address burned through it in seconds.
    #
    # Worse than the behaviour was the shape of the defect: the docstring WAS
    # the specification, and it was lying. Nobody writes a test for something
    # the comments say is already handled.
    return key


#: Route signature helper: `limit_key: LoginRateLimitKey`.
LoginRateLimitKey = Annotated[str, Depends(rate_limit_login)]


@dataclass(frozen=True)
class QuestionLimiters:
    """The two limits on /ask. See ASK_LIMIT_PER_MINUTE for why two."""

    minute: SlidingWindowRateLimiter
    day: SlidingWindowRateLimiter


@lru_cache
def get_question_limiters() -> QuestionLimiters:
    """One pair per process. Same pattern as get_settings."""
    settings = get_settings()
    return QuestionLimiters(
        minute=SlidingWindowRateLimiter(
            max_requests=settings.ASK_LIMIT_PER_MINUTE, window_seconds=60
        ),
        day=SlidingWindowRateLimiter(
            max_requests=settings.ASK_LIMIT_PER_DAY, window_seconds=24 * 60 * 60
        ),
    )


async def limit_questions(
    user: AnyAuthenticatedUser,
    limiters: Annotated[QuestionLimiters, Depends(get_question_limiters)],
) -> User:
    """Throttle paid questions, and return who is asking.

    KEYED ON THE PERSON, unlike login. A login attempt has no identity yet, so
    the address is all there is to go on. Here the token has been checked, so
    a colleague behind the same office network is not affected and changing
    networks does not reset the count.

    THE MINUTE IS CHECKED FIRST so that a refused burst does not also eat into
    the day's questions.

    `async` although nothing is awaited: FastAPI runs a plain `def` dependency
    in a thread pool, where two requests could both read the count before
    either one added to it. On the event loop, checking and counting are one
    step.
    """
    key = f"ask:{user.id}"

    if not limiters.minute.check(key):
        logger.warning("Question limit (minute) reached by user id=%s", user.id)
        raise RateLimitedError(
            "You are asking very quickly. Wait a moment and try again.",
            retry_after=limiters.minute.retry_after(key),
        )
    if not limiters.day.check(key):
        logger.warning("Question limit (day) reached by user id=%s", user.id)
        raise RateLimitedError(
            "You have used all of today's questions. Try again later.",
            retry_after=limiters.day.retry_after(key),
        )
    return user


#: A signed-in user who still has questions left.
AskingUser = Annotated[User, Depends(limit_questions)]
