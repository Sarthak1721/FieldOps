"""Inspection business logic."""

import logging
from collections.abc import Sequence
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.models.asset import AssetStatus
from app.models.inspection import Inspection, InspectionResult
from app.models.user import User
from app.repositories.asset import AssetRepository
from app.repositories.inspection import InspectionRepository
from app.schemas.inspection import InspectionCreate

logger = logging.getLogger(__name__)


class InspectionService:
    """Business operations on inspections."""

    def __init__(
        self,
        repository: InspectionRepository,
        asset_repository: AssetRepository,
        session: AsyncSession,
    ) -> None:
        self._repository = repository
        # A service may depend on MORE THAN ONE repository. That is normal and
        # is exactly why the service layer exists: coordinating several data
        # sources inside one transaction is business logic, and it has nowhere
        # else to live. A repository must never call another repository.
        self._assets = asset_repository
        self._session = session

    async def create(
        self, asset_id: int, payload: InspectionCreate, inspector: User
    ) -> Inspection:
        """Record an inspection against an asset.

        The asset is fetched FIRST, for two reasons that are easy to conflate:

          1. it must exist, and a soft-deleted asset must behave as if it does
             not — get_by_id already excludes those, so this yields a clean
             404 rather than a foreign-key violation surfacing as a 500,
          2. a business rule depends on its status.

        Note the inspector comes from the ACCESS TOKEN, never from the
        payload. Identity is not something a client gets to assert.
        """
        asset = await self._assets.get_by_id(asset_id)
        if asset is None:
            raise NotFoundError("Asset", asset_id)

        # A DOMAIN RULE no database constraint could express: you cannot
        # inspect equipment that has been removed from service. The asset
        # physically is not there.
        if asset.status is AssetStatus.DECOMMISSIONED:
            raise BusinessRuleError(
                f"Asset '{asset.tag}' is decommissioned and cannot be inspected."
            )

        performed_at = payload.performed_at or datetime.now(timezone.utc)

        # A mobile client syncing offline work supplies its own timestamp, so
        # it has to be validated. Without this, a wrong device clock — or a
        # malicious client — writes inspections dated next year, and every
        # "overdue" calculation silently breaks.
        if performed_at > datetime.now(timezone.utc):
            raise BusinessRuleError("performed_at cannot be in the future.")

        inspection = Inspection(
            asset_id=asset.id,
            inspector_id=inspector.id,
            result=payload.result,
            findings=payload.findings,
            performed_at=performed_at,
        )
        self._repository.add(inspection)

        # A FAILED inspection moves the asset into maintenance, in the SAME
        # transaction. Either both happen or neither does — an inspection
        # recording a failure while the asset still reads "operational" is
        # exactly the inconsistency transactions exist to prevent.
        #
        # This is also why the repository never commits: only the service
        # knows that these two writes are one business operation.
        if (
            payload.result is InspectionResult.FAIL
            and asset.status is AssetStatus.OPERATIONAL
        ):
            asset.status = AssetStatus.UNDER_MAINTENANCE
            logger.info(
                "Asset id=%s moved to under_maintenance by failed inspection",
                asset.id,
            )

        await self._session.commit()

        # Re-read through the repository rather than using the object we just
        # committed: the response embeds the inspector, and only the
        # repository's query eagerly loads it. Touching a lazy="raise"
        # relationship on the in-memory object would raise.
        created = await self._repository.get_by_id(inspection.id)
        assert created is not None  # noqa: S101 - just committed it
        logger.info(
            "Recorded inspection id=%s asset=%s result=%s",
            created.id,
            asset.tag,
            payload.result.value,
        )
        return created

    async def get(self, inspection_id: int) -> Inspection:
        inspection = await self._repository.get_by_id(inspection_id)
        if inspection is None:
            raise NotFoundError("Inspection", inspection_id)
        return inspection

    async def list_for_asset(
        self,
        asset_id: int,
        *,
        limit: int,
        offset: int,
        result_filter: InspectionResult | None = None,
    ) -> tuple[Sequence[Inspection], int]:
        """Page through one asset's inspection history.

        The asset existence check is not redundant: without it, an unknown
        asset id would return an empty page and a 200, telling the client
        "this asset has no inspections" when the truth is "there is no such
        asset". Those are different answers and clients act on them
        differently.
        """
        asset = await self._assets.get_by_id(asset_id)
        if asset is None:
            raise NotFoundError("Asset", asset_id)

        items = await self._repository.list_for_asset(
            asset_id, limit=limit, offset=offset, result_filter=result_filter
        )
        total = await self._repository.count_for_asset(
            asset_id, result_filter=result_filter
        )
        return items, total
