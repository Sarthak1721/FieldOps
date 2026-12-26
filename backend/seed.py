"""Bootstrap the database with a first admin and demo data.

THE BOOTSTRAP PROBLEM: only admins can create users via the API, so the
first admin must be created outside HTTP. This script is that outside.

Usage:
    cd backend
    python seed.py            # from the host, with .env configured
    docker compose exec api python seed.py   # inside Docker

Idempotent: skips any record that already exists (matched by email, slug or,
for a guide, its content).
"""

import asyncio
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from send_alert import DEMO_KEY

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.user import User

logger = logging.getLogger(__name__)

#: One folder per service, named after its slug. See the README in there.
SAMPLE_GUIDES = Path(__file__).parent / "sample_guides"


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
        # The first ones come with the incident that makes them worth looking
        # at: one that is on fire, one that somebody is on, one that is
        # history. An empty list demonstrates nothing. The rest is what most
        # teams run all of that on, and it brings a hundred real guides along.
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
            (
                Service(
                    slug="kubernetes",
                    name="Kubernetes cluster",
                    service_type=ServiceType.SERVER,
                    criticality=ServiceCriticality.CRITICAL,
                    team="Platform",
                    status=ServiceStatus.HEALTHY,
                ),
                Incident(
                    title="The nightly batch job has been running for hours",
                    description=(
                        "It normally takes twenty minutes, and the sales report "
                        "is waiting for it."
                    ),
                    severity=IncidentSeverity.WARNING,
                    status=IncidentStatus.OPEN,
                    opened_at=now - timedelta(minutes=40),
                    opened_by_id=lead.id,
                ),
            ),
            (
                Service(
                    slug="etcd",
                    name="etcd",
                    service_type=ServiceType.DATABASE,
                    criticality=ServiceCriticality.CRITICAL,
                    team="Platform",
                    status=ServiceStatus.HEALTHY,
                ),
                None,
            ),
            (
                Service(
                    slug="linux-servers",
                    name="Linux servers",
                    service_type=ServiceType.SERVER,
                    criticality=ServiceCriticality.HIGH,
                    team="Platform",
                    status=ServiceStatus.HEALTHY,
                ),
                None,
            ),
            (
                Service(
                    slug="prometheus",
                    name="Prometheus",
                    service_type=ServiceType.SERVER,
                    criticality=ServiceCriticality.MEDIUM,
                    team="Platform",
                    status=ServiceStatus.HEALTHY,
                ),
                None,
            ),
            (
                Service(
                    slug="alertmanager",
                    name="Alertmanager",
                    service_type=ServiceType.SERVER,
                    criticality=ServiceCriticality.HIGH,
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

        await add_alert_key(session, created_by=lead)
        queued = await add_guides(session, uploaded_by=lead)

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
        "\n"
        "  To let something break and watch the incident open by itself:\n"
        "\n"
        "  python send_alert.py\n"
    )
    if queued:
        print(
            f"  {queued} guides are waiting for the worker, which needs about a\n"
            "  minute for them. Docker runs it already. Otherwise start it with:\n"
            "\n"
            "  python -m app.worker\n"
        )


async def add_alert_key(session: "AsyncSession", *, created_by: "User") -> None:
    """Connect the demo cluster to a monitoring system that does not exist.

    send_alert.py plays its part, with a key that anybody can read there. A key
    that is already in place stays: somebody may have created it to connect a
    real one.
    """
    from sqlalchemy import select

    from app.core.security import hash_key
    from app.models.alert import AlertKey
    from app.models.service import Service

    service_id = await session.scalar(
        select(Service.id).where(
            Service.slug == "kubernetes", Service.deleted_at.is_(None)
        )
    )
    if service_id is None or await session.get(AlertKey, service_id):
        logger.info("No demo key for alerts, or one that is already there")
        return

    session.add(
        AlertKey(
            service_id=service_id,
            key_hash=hash_key(DEMO_KEY),
            created_by_id=created_by.id,
        )
    )
    await session.commit()
    logger.info("Created the demo key for alerts")


async def add_guides(session: "AsyncSession", *, uploaded_by: "User") -> int:
    """Put every sample guide in the queue. Returns how many were new.

    UPLOADED LIKE ANY OTHER, through GuideService, instead of writing rows as
    above. A guide is a file and a row that have to match, and the service
    already knows how to do that and how to recognise one that is there.
    """
    from sqlalchemy import select

    from app.core.config import get_settings
    from app.core.exceptions import ConflictError
    from app.models.service import Service
    from app.repositories.guide import GuideRepository
    from app.repositories.service import ServiceRepository
    from app.services.embedding import get_embedding_model
    from app.services.guide import GuideService

    guides = GuideService(
        GuideRepository(session),
        ServiceRepository(session),
        get_embedding_model(),   # not loaded: only the worker needs it
        session,
        get_settings(),
    )
    queued = 0

    for folder in sorted(path for path in SAMPLE_GUIDES.iterdir() if path.is_dir()):
        service_id = await session.scalar(
            select(Service.id).where(
                Service.slug == folder.name, Service.deleted_at.is_(None)
            )
        )
        if service_id is None:
            logger.info("Service %s was deleted, skipping its guides", folder.name)
            continue

        # From Z to A, because the app lists the newest guide first.
        for path in sorted(folder.glob("*.md"), reverse=True):
            try:
                await guides.upload(
                    service_id,
                    filename=path.name,
                    content=path.read_bytes(),
                    title=None,   # the file is named after the alert
                    uploaded_by=uploaded_by,
                )
                queued += 1
            except ConflictError:
                logger.debug("Guide %s already exists, skipping", path.stem)

        logger.info("Guides for %s are in place", folder.name)

    return queued


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
    # Would be one line for each of a hundred guides.
    logging.getLogger("app.services.guide").setLevel(logging.WARNING)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(130)
