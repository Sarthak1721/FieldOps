"""Bootstrap the database with a first admin and demo data.

THE BOOTSTRAP PROBLEM: only admins can create users via the API, so the
first admin must be created outside HTTP. This script is that outside.

Usage:
    cd backend
    python seed.py            # from the host, with .env configured
    docker compose exec api python seed.py   # inside Docker

Idempotent: skips any record that already exists (matched by email or slug).
"""

import asyncio
import logging
import sys
from datetime import datetime, timedelta, timezone

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
logger = logging.getLogger(__name__)


async def main() -> None:
    # Imports inside the function so the module can be imported without
    # side effects — the same discipline as app/main.py.
    from sqlalchemy import select

    from app.core.config import get_settings
    from app.core.security import hash_password
    from app.db.session import dispose_engine, get_sessionmaker
    from app.models.incident import Incident, IncidentSeverity, IncidentStatus
    from app.models.service import (
        Service,
        ServiceCriticality,
        ServiceStatus,
        ServiceType,
    )
    from app.models.user import User, UserRole

    settings = get_settings()

    # REFUSE ANYWHERE BUT LOCAL DEVELOPMENT.
    #
    # This script hardcodes weak demo passwords, which is fine for a throwaway
    # database on a laptop and a serious problem anywhere else: run it against
    # a real deployment and you have just created an administrator whose
    # password is "admin123", silently, with a success message.
    #
    # The guard is what makes the hardcoded passwords defensible. Without it,
    # the only thing standing between a demo convenience and a production
    # admin account is somebody reading the docstring first.
    #
    # NOTE FOR ANYONE READING THIS AS A SECURITY QUESTION: the passwords below
    # were invisible to the repository's own secret scan, which looks for
    # token SHAPES and for assignments in .env files. `"password": "admin123"`
    # inside a .py file is neither. A scan passing means no token-shaped
    # secret is committed — it has never meant no weak credential is.
    if settings.ENVIRONMENT != "local":
        logger.error(
            "seed.py refuses to run with ENVIRONMENT=%s. It creates accounts "
            "with known demo passwords and is for local development only. "
            "Bootstrap a real deployment with a one-off script and a real "
            "password instead.",
            settings.ENVIRONMENT,
        )
        raise SystemExit(1)

    session_factory = get_sessionmaker()

    async with session_factory() as session:
        # ── Users ─────────────────────────────────────────────────────
        # ".local" is an RFC 6762 mDNS special-use domain, and Pydantic's
        # EmailStr (via email-validator) rejects it as a syntax error — not a
        # deliverability check, so there is no setting that waives it. Any
        # user seeded with a ".local" address could never pass the /auth/login
        # request body validation, ever. ".dev" is a normal ICANN gTLD and
        # is not on the IANA special-use registry, so it validates cleanly.
        users = [
            {
                "email": "admin@fieldops.dev",
                "full_name": "Admin User",
                "role": UserRole.ADMIN,
                "password": "admin123",
            },
            {
                "email": "lead@fieldops.dev",
                "full_name": "Asha Rao",
                "role": UserRole.LEAD,
                "password": "lead1234",
            },
            {
                "email": "engineer@fieldops.dev",
                "full_name": "Ravi Kumar",
                "role": UserRole.ENGINEER,
                "password": "engineer123",
            },
        ]

        for u in users:
            existing = (
                await session.execute(
                    select(User).where(User.email == u["email"])
                )
            ).scalar_one_or_none()

            if existing:
                logger.info("User %s already exists, skipping", u["email"])
                continue

            session.add(
                User(
                    email=u["email"],
                    full_name=u["full_name"],
                    role=u["role"],
                    password_hash=hash_password(
                        u["password"], rounds=settings.BCRYPT_ROUNDS
                    ),
                )
            )
            logger.info("Created %s (%s)", u["email"], u["role"].value)

        await session.commit()

        people = {
            user.email: user
            for user in (
                await session.execute(
                    select(User).where(User.email.in_([u["email"] for u in users]))
                )
            ).scalars()
        }
        engineer = people["engineer@fieldops.dev"]
        lead = people["lead@fieldops.dev"]

        # ── Services ────────────────────────────────────────────────────
        #
        # Each comes with the incident that makes it worth looking at: one
        # that is on fire, one that somebody is on, one that is history, and
        # one with nothing wrong. An empty list demonstrates nothing.
        now = datetime.now(timezone.utc)
        demo = [
            (
                Service(
                    slug="checkout-api",
                    name="Checkout API",
                    service_type=ServiceType.API,
                    criticality=ServiceCriticality.CRITICAL,
                    team="Payments",
                    url="https://api.example.com/checkout",
                    # Down because of the incident below. The API would have
                    # done this itself; writing rows directly skips that rule.
                    status=ServiceStatus.DOWN,
                ),
                Incident(
                    title="Checkout returns 502 for every order",
                    description=(
                        "Started right after the last deploy. The load balancer "
                        "says it has no healthy backends."
                    ),
                    severity=IncidentSeverity.CRITICAL,
                    status=IncidentStatus.OPEN,
                    opened_at=now - timedelta(minutes=12),
                    opened_by_id=engineer.id,
                ),
            ),
            (
                Service(
                    slug="orders-db",
                    name="Orders database",
                    service_type=ServiceType.DATABASE,
                    criticality=ServiceCriticality.CRITICAL,
                    team="Platform",
                    status=ServiceStatus.HEALTHY,
                ),
                Incident(
                    title="Disk is 85% full and still growing",
                    severity=IncidentSeverity.WARNING,
                    status=IncidentStatus.ACKNOWLEDGED,
                    opened_at=now - timedelta(hours=3),
                    opened_by_id=lead.id,
                    acknowledged_at=now - timedelta(hours=2, minutes=50),
                    acknowledged_by_id=engineer.id,
                ),
            ),
            (
                Service(
                    slug="storefront",
                    name="Storefront",
                    service_type=ServiceType.WEBSITE,
                    criticality=ServiceCriticality.HIGH,
                    team="Web",
                    url="https://shop.example.com",
                    status=ServiceStatus.HEALTHY,
                ),
                Incident(
                    title="Home page is blank after the release",
                    severity=IncidentSeverity.CRITICAL,
                    status=IncidentStatus.RESOLVED,
                    opened_at=now - timedelta(days=1, minutes=26),
                    opened_by_id=engineer.id,
                    acknowledged_at=now - timedelta(days=1, minutes=22),
                    acknowledged_by_id=lead.id,
                    resolved_at=now - timedelta(days=1),
                    resolved_by_id=lead.id,
                    resolution=(
                        "Rolled back to the previous release. The new one was "
                        "built without its API address."
                    ),
                ),
            ),
            (
                Service(
                    slug="email-queue",
                    name="Email queue",
                    service_type=ServiceType.QUEUE,
                    criticality=ServiceCriticality.MEDIUM,
                    team="Platform",
                    status=ServiceStatus.HEALTHY,
                ),
                None,
            ),
        ]

        for service, incident in demo:
            # Deleted ones count: somebody removed it on purpose, and running
            # this again must not bring it back. There can be several, hence
            # the limit.
            existing = (
                await session.execute(
                    select(Service.id).where(Service.slug == service.slug).limit(1)
                )
            ).scalar_one_or_none()

            if existing:
                logger.info("Service %s already exists, skipping", service.slug)
                continue

            session.add(service)
            await session.flush()   # gives the service its id
            if incident is not None:
                incident.service_id = service.id
                session.add(incident)
            logger.info("Created service %s", service.slug)

        await session.commit()

    await dispose_engine()

    print(
        "\n"
        "──────────────────────────────────────────────\n"
        "  Seed complete. You can now log in with:\n"
        "\n"
        "  Admin:      admin@fieldops.dev / admin123\n"
        "  Lead:       lead@fieldops.dev / lead1234\n"
        "  Engineer:   engineer@fieldops.dev / engineer123\n"
        "──────────────────────────────────────────────\n"
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(130)
