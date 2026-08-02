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

# NOTE `datetime.UTC` is a Python 3.11+ alias. This project targets 3.10,
# where only `timezone.utc` exists — the same object, older spelling.
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.models.asset import (
    ALLOWED_STATUS_TRANSITIONS,
    Asset,
    AssetStatus,
    AssetType,
)
from app.repositories.asset import AssetRepository
from app.schemas.asset import AssetCreate, AssetUpdate
from app.schemas.sorting import AssetSortField, SortOrder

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
        sort_by: AssetSortField = AssetSortField.CREATED_AT,
        sort_order: SortOrder = SortOrder.DESC,
    ) -> tuple[Sequence[Asset], int]:
        """Return one page of assets and the total matching count."""
        items = await self._repository.list(
            limit=limit,
            offset=offset,
            status=status,
            asset_type=asset_type,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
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

    async def change_status(
        self, asset_id: int, new_status: AssetStatus, reason: str | None = None
    ) -> Asset:
        """Move an asset to a new lifecycle status, enforcing the state machine.

        This is the first REAL business rule in the project — a constraint
        that exists purely because the domain says so. It is not a type
        error, not a uniqueness violation, and no database constraint can
        express it. It lives here because this is where domain rules live.

        Note it raises BusinessRuleError, which maps to 422: the request is
        syntactically perfect and every field is valid; the operation is
        simply not allowed from the current state.
        """
        asset = await self.get(asset_id)

        # A no-op transition is not an error. Idempotence: a client retrying
        # after a timeout should succeed, not get a confusing 422 about a
        # change that already happened.
        if asset.status == new_status:
            return asset

        allowed = ALLOWED_STATUS_TRANSITIONS[asset.status]
        if new_status not in allowed:
            permitted = (
                ", ".join(sorted(s.value for s in allowed)) or "nothing (terminal)"
            )
            raise BusinessRuleError(
                f"Cannot change status from '{asset.status.value}' to "
                f"'{new_status.value}'. Allowed from "
                f"'{asset.status.value}': {permitted}."
            )

        previous = asset.status
        asset.status = new_status
        await self._session.commit()
        await self._session.refresh(asset)

        # Logged at INFO with both states. Status changes are exactly what an
        # incident review reconstructs afterwards, and "it changed" is useless
        # without "from what, to what, and why".
        logger.info(
            "Asset id=%s status %s -> %s (reason=%s)",
            asset.id,
            previous.value,
            new_status.value,
            reason or "not given",
        )
        return asset

    async def delete(self, asset_id: int) -> None:
        """SOFT delete: mark the asset as deleted without destroying the row.

        Why soft rather than hard:
          * accidental deletion becomes a five-minute restore instead of a
            backup recovery,
          * Phase 5 gives assets inspection history; hard-deleting would
            either orphan those rows or cascade-destroy the record of work
            that genuinely happened,
          * regulated industries frequently require retention.

        What it costs: every read must exclude deleted rows. That filter
        lives in the repository and nowhere else, so it cannot be forgotten
        one query at a time.

        `get()` already excludes deleted rows, so deleting twice raises
        NotFoundError on the second call — the row is not visible any more.
        """
        asset = await self.get(asset_id)

        # Timestamp generated here rather than by the database, because this
        # is one UPDATE among possibly several in the transaction and they
        # should all record the same instant.
        # Timezone-AWARE, always. The column is TIMESTAMPTZ; storing a naive
        # datetime would make the instant ambiguous the moment this runs
        # anywhere other than a UTC server.
        asset.deleted_at = datetime.now(timezone.utc)
        await self._session.commit()
        logger.info("Soft-deleted asset id=%s tag=%s", asset_id, asset.tag)

    async def restore(self, asset_id: int) -> Asset:
        """Undo a soft delete.

        The entire payoff for soft deletion, and the reason it is worth its
        cost. Note `include_deleted=True`: this is one of the few operations
        that must see rows the rest of the application cannot.

        The tag may have been reused while this asset was deleted — the
        partial unique index only covers live rows — so restoring can
        conflict. We check for that and return a 409 rather than letting the
        database raise a duplicate-key error the user cannot interpret.
        """
        asset = await self._repository.get_by_id(asset_id, include_deleted=True)
        if asset is None:
            raise NotFoundError("Asset", asset_id)

        if asset.deleted_at is None:
            # Idempotent: restoring a live asset is a no-op, not an error.
            return asset

        clash = await self._repository.get_by_tag(asset.tag)
        if clash is not None:
            raise ConflictError(
                f"Cannot restore: tag '{asset.tag}' is now used by asset "
                f"{clash.id}.",
                field="tag",
            )

        asset.deleted_at = None
        await self._session.commit()
        await self._session.refresh(asset)
        logger.info("Restored asset id=%s tag=%s", asset.id, asset.tag)
        return asset
