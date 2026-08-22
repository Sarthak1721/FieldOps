"""Bootstrap the database with a first admin and demo data.

THE BOOTSTRAP PROBLEM: only admins can create users via the API, so the
first admin must be created outside HTTP. This script is that outside.

Usage:
    cd backend
    python seed.py            # from the host, with .env configured
    docker compose exec api python seed.py   # inside Docker

Idempotent: skips any record that already exists (matched by email or tag).
"""

import asyncio
import logging
import sys

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
logger = logging.getLogger(__name__)


async def main() -> None:
    # Imports inside the function so the module can be imported without
    # side effects — the same discipline as app/main.py.
    from sqlalchemy import select

    from app.core.config import get_settings
    from app.core.security import hash_password
    from app.db.session import dispose_engine, get_sessionmaker
    from app.models.asset import Asset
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
                "email": "supervisor@fieldops.dev",
                "full_name": "Jane Supervisor",
                "role": UserRole.SUPERVISOR,
                "password": "super123",
            },
            {
                "email": "tech@fieldops.dev",
                "full_name": "Mike Technician",
                "role": UserRole.TECHNICIAN,
                "password": "tech1234",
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

        # ── Assets ────────────────────────────────────────────────────
        assets = [
            {
                "tag": "PUMP-001",
                "name": "Main Coolant Pump",
                "asset_type": "pump",
                "location": "Building A, Bay 3",
                "manufacturer": "Grundfos",
                "model_number": "CR 32-2",
                "serial_number": "GF-2024-88412",
                "criticality": "high",
            },
            {
                "tag": "COMP-001",
                "name": "Air Compressor Unit 1",
                "asset_type": "compressor",
                "location": "Utility Room B",
                "manufacturer": "Atlas Copco",
                "model_number": "GA 37",
                "serial_number": "AC-2023-55210",
                "criticality": "medium",
            },
            {
                # "conveyor" is not one of AssetType's members (see
                # app/models/asset.py) — the DB enum only has pump, compressor,
                # valve, motor, heat_exchanger, turbine. This entry used to
                # crash the whole asset-seeding block on insert.
                "tag": "MOTOR-001",
                "name": "Assembly Line Drive Motor",
                "asset_type": "motor",
                "location": "Production Hall, Line 2",
                "manufacturer": "Hytrol",
                "model_number": "EZLogic 24",
                "serial_number": "HY-2022-10045",
                "criticality": "high",
            },
            {
                "tag": "PUMP-002",
                "name": "Boiler Feed Pump",
                "asset_type": "pump",
                "location": "Boiler Room",
                "manufacturer": "KSB",
                "model_number": "Etanorm 50-200",
                "serial_number": "KSB-2024-33109",
                "criticality": "critical",
            },
        ]

        for a in assets:
            existing = (
                await session.execute(
                    select(Asset).where(Asset.tag == a["tag"])
                )
            ).scalar_one_or_none()

            if existing:
                logger.info("Asset %s already exists, skipping", a["tag"])
                continue

            session.add(Asset(**a))
            logger.info("Created asset %s", a["tag"])

        await session.commit()

    await dispose_engine()

    print(
        "\n"
        "──────────────────────────────────────────────\n"
        "  Seed complete. You can now log in with:\n"
        "\n"
        "  Admin:       admin@fieldops.dev / admin123\n"
        "  Supervisor:  supervisor@fieldops.dev / super123\n"
        "  Technician:  tech@fieldops.dev / tech1234\n"
        "──────────────────────────────────────────────\n"
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(130)
