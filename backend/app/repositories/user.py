"""User data access. The only place user SQL lives."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User


class UserRepository:
    """Query and persist User rows. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, user_id: int) -> User | None:
        """Fetch by primary key, INCLUDING deactivated accounts.

        Deliberate: the caller needs to know the difference between "no such
        user" and "user is deactivated", and those need different handling.
        Filtering here would collapse them.
        """
        return await self._session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        """Fetch by login identifier.

        Callers must pass an already-normalised (lowercased) email. The
        schema layer does that; doing it again here would hide a bug where
        some other caller forgot.
        """
        result = await self._session.execute(
            select(User).where(User.email == email)
        )
        return result.scalar_one_or_none()

    def add(self, user: User) -> User:
        """Stage a new user. No SQL runs until flush or commit."""
        self._session.add(user)
        return user
