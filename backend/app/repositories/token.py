"""Revoked-token data access."""

from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.token import RevokedToken


class RevokedTokenRepository:
    """Query and persist denylist entries. Never commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def is_revoked(self, jti: str) -> bool:
        """Has this token been revoked?

        SELECT 1 ... LIMIT 1 rather than loading the row: we only need the
        yes/no, and fetching columns we will not read is wasted I/O on a
        path that runs during every token refresh.
        """
        result = await self._session.execute(
            select(func.count())
            .select_from(RevokedToken)
            .where(RevokedToken.jti == jti)
            .limit(1)
        )
        return result.scalar_one() > 0

    def revoke(self, *, jti: str, expires_at: datetime) -> RevokedToken:
        """Stage a revocation. No commit.

        `expires_at` comes from the token's own `exp` claim. Storing it is
        what lets the cleanup below delete the row once the token would be
        rejected by signature validation anyway.
        """
        entry = RevokedToken(jti=jti, expires_at=expires_at)
        self._session.add(entry)
        return entry

    async def purge_expired(self, *, now: datetime) -> int:
        """Delete denylist rows for tokens that have already expired.

        Run on a schedule. WITHOUT THIS THE TABLE GROWS FOREVER, and it sits
        on the hot path of your authentication system — a denylist that has
        accumulated ten million dead rows makes every refresh slower.

        An expired token is rejected by signature validation regardless, so
        its denylist row stops being load-bearing the moment it expires.
        Returns the number of rows removed, so the job can log it.
        """
        result = await self._session.execute(
            delete(RevokedToken).where(RevokedToken.expires_at < now)
        )
        return result.rowcount or 0
