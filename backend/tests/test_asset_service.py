"""Unit tests for AssetService — no database, no HTTP.

WHY A FAKE REPOSITORY

This is the payoff for the layered architecture. AssetService depends on an
AssetRepository, so we can hand it a fake and test the BUSINESS RULES in
microseconds without Postgres running.

If the service built its own queries, none of this would be possible: every
test of a business rule would need a database, and the suite would be slow
enough that people stop running it.

Note also what is NOT here: no HTTP status codes. The service raises domain
exceptions; whether NotFoundError becomes a 404 is tested at the API level,
in test_assets_api.py. Each layer is tested at its own boundary.
"""

from collections.abc import Sequence

import pytest

from app.core.exceptions import ConflictError, NotFoundError
from app.models.asset import Asset, AssetCriticality, AssetType
from app.schemas.asset import AssetCreate, AssetUpdate
from app.services.asset import AssetService


class FakeRepository:
    """An in-memory stand-in for AssetRepository.

    It implements the same method names the service calls, and nothing else.
    That is the definition of a good test double: it satisfies the collaborator
    contract without reimplementing the collaborator.
    """

    def __init__(self, assets: list[Asset] | None = None) -> None:
        self.assets = assets or []
        self.added: list[Asset] = []
        self.deleted: list[Asset] = []

    async def get_by_id(self, asset_id: int) -> Asset | None:
        return next((a for a in self.assets if a.id == asset_id), None)

    async def get_by_tag(self, tag: str) -> Asset | None:
        return next((a for a in self.assets if a.tag == tag), None)

    async def list(self, **kwargs: object) -> Sequence[Asset]:
        return self.assets

    async def count(self, **kwargs: object) -> int:
        return len(self.assets)

    def add(self, asset: Asset) -> Asset:
        self.added.append(asset)
        self.assets.append(asset)
        return asset

    async def delete(self, asset: Asset) -> None:
        self.deleted.append(asset)
        self.assets.remove(asset)


class FakeSession:
    """Records transaction calls so tests can assert on them."""

    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.refreshed: list[object] = []

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def refresh(self, obj: object) -> None:
        self.refreshed.append(obj)


def make_asset(asset_id: int = 1, tag: str = "PUMP-001") -> Asset:
    return Asset(
        id=asset_id,
        tag=tag,
        name="Feed Pump A",
        asset_type=AssetType.PUMP,
        location="Building 4",
        criticality=AssetCriticality.MEDIUM,
    )


def make_payload(tag: str = "PUMP-002") -> AssetCreate:
    return AssetCreate(
        tag=tag,
        name="Feed Pump B",
        asset_type=AssetType.PUMP,
        location="Building 4",
    )


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


# --- get --------------------------------------------------------------------


async def test_get_returns_the_asset(session: FakeSession) -> None:
    asset = make_asset()
    service = AssetService(FakeRepository([asset]), session)

    assert await service.get(1) is asset


async def test_get_raises_not_found_for_a_missing_id(session: FakeSession) -> None:
    """The SERVICE decides that absence is an error.

    The repository returns None — a neutral fact about data. Turning that
    into an exception is a business judgement, which is why it lives here.
    """
    service = AssetService(FakeRepository([]), session)

    with pytest.raises(NotFoundError) as exc_info:
        await service.get(999)

    assert exc_info.value.resource == "Asset"
    assert exc_info.value.identifier == 999


# --- create -----------------------------------------------------------------


async def test_create_persists_and_commits(session: FakeSession) -> None:
    repository = FakeRepository([])
    service = AssetService(repository, session)

    asset = await service.create(make_payload())

    assert asset.tag == "PUMP-002"
    assert repository.added == [asset]
    # Exactly one commit: the whole operation is ONE transaction.
    assert session.commits == 1


async def test_create_rejects_a_duplicate_tag(session: FakeSession) -> None:
    """409, not 400. The payload is valid; the world makes it impossible."""
    repository = FakeRepository([make_asset(tag="PUMP-002")])
    service = AssetService(repository, session)

    with pytest.raises(ConflictError) as exc_info:
        await service.create(make_payload(tag="PUMP-002"))

    assert exc_info.value.field == "tag"
    # Nothing was written and nothing was committed.
    assert repository.added == []
    assert session.commits == 0


# --- update -----------------------------------------------------------------


async def test_update_applies_only_the_fields_that_were_sent(
    session: FakeSession,
) -> None:
    """THE MOST IMPORTANT TEST IN THIS FILE.

    This is what `exclude_unset=True` buys. AssetUpdate has nine optional
    fields; the client sent one. Every other field must be untouched.

    Without exclude_unset, the eight unsent fields would arrive as None and
    this PATCH would silently wipe name, manufacturer, notes and the rest.
    That bug destroys data and produces no error.
    """
    asset = make_asset()
    asset.manufacturer = "Grundfos"
    asset.notes = "Rebuilt 2024"
    service = AssetService(FakeRepository([asset]), session)

    updated = await service.update(1, AssetUpdate(location="Building 7"))

    assert updated.location == "Building 7"
    assert updated.manufacturer == "Grundfos"   # untouched
    assert updated.notes == "Rebuilt 2024"      # untouched
    assert updated.name == "Feed Pump A"        # untouched


async def test_update_can_explicitly_clear_a_field(session: FakeSession) -> None:
    """Sending null must CLEAR a field, not be ignored.

    This is the other half of exclude_unset: "not sent" and "sent as null"
    are different intentions, and the API must honour both.
    """
    asset = make_asset()
    asset.manufacturer = "Grundfos"
    service = AssetService(FakeRepository([asset]), session)

    updated = await service.update(1, AssetUpdate(manufacturer=None))

    assert updated.manufacturer is None


async def test_update_with_an_empty_body_does_not_commit(
    session: FakeSession,
) -> None:
    """No changes means no write — so updated_at is not bumped.

    Bumping a timestamp for a request that changed nothing corrupts audit
    trails and triggers pointless cache invalidation downstream.
    """
    service = AssetService(FakeRepository([make_asset()]), session)

    await service.update(1, AssetUpdate())

    assert session.commits == 0


async def test_update_raises_not_found_for_a_missing_id(
    session: FakeSession,
) -> None:
    service = AssetService(FakeRepository([]), session)

    with pytest.raises(NotFoundError):
        await service.update(999, AssetUpdate(name="New"))


# --- delete -----------------------------------------------------------------


async def test_delete_removes_and_commits(session: FakeSession) -> None:
    asset = make_asset()
    repository = FakeRepository([asset])
    service = AssetService(repository, session)

    await service.delete(1)

    assert repository.deleted == [asset]
    assert session.commits == 1


async def test_delete_raises_not_found_for_a_missing_id(
    session: FakeSession,
) -> None:
    service = AssetService(FakeRepository([]), session)

    with pytest.raises(NotFoundError):
        await service.delete(999)
