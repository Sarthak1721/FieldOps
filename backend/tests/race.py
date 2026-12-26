"""Two people, or a person and a program, at the same moment.

The db_session fixture cannot do this. Its whole trick is that everything shares
one connection, and one connection cannot race itself. So these commit for real,
on a connection each, and tidy up afterwards.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.core.exceptions import BusinessRuleError, ConflictError
from app.db.session import SESSION_OPTIONS
from app.models.incident import Incident, IncidentSeverity
from app.models.service import Service, ServiceStatus, ServiceType
from app.models.user import User
from app.repositories.incident import IncidentRepository
from app.repositories.service import ServiceRepository
from app.schemas.incident import IncidentCreate
from app.services.catalog import ServiceCatalog
from app.services.incident import IncidentService

SessionFactory = Callable[[], AsyncSession]


class SlowIncidents(IncidentRepository):
    """Looks at what is unresolved, then hesitates before acting on it.

    A race that needs lucky timing makes a test that passes for the wrong
    reason most of the time. This leaves the gap open long enough for the other
    person to walk into it, every time, unless something is stopping them.
    """

    async def count(self, **filters: object) -> int:
        seen = await super().count(**filters)
        await asyncio.sleep(0.2)
        return seen


class World:
    """One service and two people, committed where every connection sees them."""

    def __init__(self, new_session: SessionFactory) -> None:
        self.new_session = new_session
        self.service_id = 0
        self.asha_id = 0
        self.ravi_id = 0

    @asynccontextmanager
    async def incidents(self) -> AsyncIterator[tuple[IncidentService, AsyncSession]]:
        async with self.new_session() as session:
            yield (
                IncidentService(
                    SlowIncidents(session), ServiceRepository(session), session
                ),
                session,
            )

    async def open(self, title: str = "Checkout returns 502") -> int:
        async with self.incidents() as (incidents, session):
            asha = await session.get(User, self.asha_id)
            incident = await incidents.open(
                self.service_id,
                IncidentCreate(title=title, severity=IncidentSeverity.CRITICAL),
                asha,
            )
            return incident.id

    async def acknowledge(self, incident_id: int, user_id: int) -> str:
        async with self.incidents() as (incidents, session):
            user = await session.get(User, user_id)
            try:
                await incidents.acknowledge(incident_id, user)
            except ConflictError:
                return "conflict"
            return "taken"

    async def resolve(self, incident_id: int, user_id: int) -> str:
        async with self.incidents() as (incidents, session):
            user = await session.get(User, user_id)
            try:
                await incidents.resolve(incident_id, user, f"Fixed by {user_id}.")
            except ConflictError:
                return "conflict"
            return "resolved"

    async def retire(self) -> str:
        async with self.new_session() as session:
            catalog = ServiceCatalog(
                ServiceRepository(session), SlowIncidents(session), session
            )
            try:
                await catalog.change_status(self.service_id, ServiceStatus.RETIRED)
            except BusinessRuleError:
                return "refused"
            return "retired"

    async def try_to_open(self) -> str:
        try:
            await self.open()
        except BusinessRuleError:
            return "refused"
        return "opened"

    async def service_status(self) -> ServiceStatus:
        async with self.new_session() as session:
            service = await session.get(Service, self.service_id)
            return service.status


@pytest.fixture
async def world(test_database: None) -> AsyncIterator[World]:
    engine = create_async_engine(
        get_settings().sqlalchemy_database_uri, poolclass=NullPool
    )
    world = World(lambda: AsyncSession(bind=engine, **SESSION_OPTIONS))

    async with world.new_session() as session:
        asha, ravi = (
            User(email=f"{name}@race.example.com", full_name=name, password_hash="x")
            for name in ("asha", "ravi")
        )
        service = Service(
            slug="race-api", name="Race", service_type=ServiceType.API, team="Race"
        )
        session.add_all([asha, ravi, service])
        await session.commit()
        world.asha_id, world.ravi_id = asha.id, ravi.id
        world.service_id = service.id

    try:
        yield world
    finally:
        async with world.new_session() as session:
            await session.execute(
                delete(Incident).where(Incident.service_id == world.service_id)
            )
            await session.execute(delete(Service).where(Service.id == world.service_id))
            await session.execute(
                delete(User).where(User.id.in_([world.asha_id, world.ravi_id]))
            )
            await session.commit()
        await engine.dispose()


async def together(*people: Awaitable[str]) -> list[str]:
    """Everyone at once. The timeout turns a deadlock into a failure."""
    return list(await asyncio.wait_for(asyncio.gather(*people), timeout=10))
