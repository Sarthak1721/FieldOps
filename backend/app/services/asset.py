"""Asset business logic and transaction boundaries.

Rules for this layer:
  * it knows about the domain and the repository,
  * it knows NOTHING about HTTP. No FastAPI import appears in this file, and
    that is the test of whether the architecture is real,
  * it OWNS the transaction. Only the service knows when a business
    operation is complete, so only the service commits.

You could import this module in a CLI script, a Celery worker or a test with
no web server installed, and it would work unchanged. That is the point.
"""

import logging
from collections.abc import Sequence

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.models.asset import Asset, AssetStatus, AssetType
from app.repositories.asset import AssetRepository
from app.schemas.asset import AssetCreate, AssetUpdate

logger = logging.getLogger(__name__)


class AssetService:
    """Business operations on assets."""

    def __init__(self, repository: AssetRepository, session: AsyncSession) -> None:
        self._repository = repository
        # The service holds the session ONLY to control the transaction
        # (commit / rollback). It must never build queries with it — that is
        # the repository's job, and reaching around the repository here is
        # how layering quietly dies.
        self._session = session

    # --- Reads --------------------------------------------------------------

    async def get(self, asset_id: int) -> Asset:
        """Fetch an asset, or raise.

        Note the difference from the repository: the repo returns None for
        "no row", which is a neutral fact about data. The SERVICE decides
        that absence is an error worth raising. Data access reports; business
        logic judges.
        """
        asset = await self._repository.get_by_id(asset_id)
        if asset is None:
            raise NotFoundError("Asset", asset_id)
        return asset

    async def list(
        self,
        *,
        limit: int,
        offset: int,
        status: AssetStatus | None = None,
        asset_type: AssetType | None = None,
        search: str | None = None,
    ) -> tuple[Sequence[Asset], int]:
        """Return one page of assets and the total matching count."""
        items = await self._repository.list(
            limit=limit,
            offset=offset,
            status=status,
            asset_type=asset_type,
            search=search,
        )
        total = await self._repository.count(
            status=status, asset_type=asset_type, search=search
        )
        return items, total

    # --- Writes -------------------------------------------------------------

    async def create(self, payload: AssetCreate) -> Asset:
        """Create an asset, enforcing tag uniqueness.

        NOTE THE DOUBLE CHECK, and why it is not redundant:

        The pre-check (`get_by_tag`) exists to produce a clear 409 with the
        offending field named. But between that SELECT and our INSERT another
        request can insert the same tag — a classic TOCTOU (time-of-check to
        time-of-use) race. So we ALSO catch IntegrityError from the database's
        UNIQUE constraint.

        The database constraint is the real guarantee; the pre-check is only
        for a better error message. If you keep just one, keep the constraint.
        Application-level uniqueness checks without a UNIQUE index are one of
        the most common data-integrity bugs in production systems.
        """
        existing = await self._repository.get_by_tag(payload.tag)
        if existing is not None:
            raise ConflictError(
                f"An asset with tag '{payload.tag}' already exists.", field="tag"
            )

        asset = Asset(**payload.model_dump())
        self._repository.add(asset)

        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            logger.warning("Race lost on tag uniqueness for %s", payload.tag)
            raise ConflictError(
                f"An asset with tag '{payload.tag}' already exists.", field="tag"
            ) from exc

        # After commit the object is still usable because we set
        # expire_on_commit=False on the sessionmaker in Phase 2A. Without
        # that, reading asset.id here would fire a fresh SELECT — and under
        # asyncio it would raise MissingGreenlet instead.
        await self._session.refresh(asset)
        logger.info("Created asset id=%s tag=%s", asset.id, asset.tag)
        return asset

    async def update(self, asset_id: int, payload: AssetUpdate) -> Asset:
        """Apply a PARTIAL update.

        `exclude_unset=True` is the whole trick. It returns only the keys the
        client ACTUALLY SENT, which is what makes PATCH semantics work:

            {"name": "New"}            -> {"name": "New"}
            {"manufacturer": null}     -> {"manufacturer": None}   clear it
            {}                         -> {}                       no change

        Without it, every unsent field would come back as its default (None)
        and a PATCH of one field would wipe every other field on the row.
        That bug is silent, common, and destroys data.
        """
        asset = await self.get(asset_id)

        changes = payload.model_dump(exclude_unset=True)
        if not changes:
            # Nothing to do. Returning early avoids bumping updated_at for a
            # request that changed nothing, which would corrupt audit trails.
            return asset

        for field, value in changes.items():
            setattr(asset, field, value)

        await self._session.commit()
        await self._session.refresh(asset)
        logger.info("Updated asset id=%s fields=%s", asset.id, sorted(changes))
        return asset

    async def delete(self, asset_id: int) -> None:
        """Delete an asset permanently.

        A HARD delete, deliberately, and worth a word because real systems
        usually want a SOFT delete (a `deleted_at` column, filtered out of
        every query). Soft deletes preserve history, make "undo" possible,
        and stop foreign keys from breaking.

        We hard-delete for now because assets have no children yet. The
        moment inspections reference assets in Phase 5 this becomes a real
        decision: deleting an asset would either orphan or cascade-destroy
        its entire inspection history. We will revisit it there rather than
        pretend the question does not exist.
        """
        asset = await self.get(asset_id)
        await self._repository.delete(asset)
        await self._session.commit()
        logger.info("Deleted asset id=%s tag=%s", asset_id, asset.tag)
