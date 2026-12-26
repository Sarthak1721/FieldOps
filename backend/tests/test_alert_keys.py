"""The keys that monitoring systems use instead of signing in."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import seed
import send_alert
from app.core.security import hash_key
from app.models.alert import AlertKey
from app.models.user import User, UserRole
from tests.conftest import auth_header, make_client_for_role
from tests.test_incidents_api import SERVICES, make_service

pytestmark = pytest.mark.integration


async def test_a_key_is_shown_once_and_stored_as_a_hash(
    lead_client: AsyncClient, db_session: AsyncSession
) -> None:
    url = f"{SERVICES}/{await make_service(lead_client)}/alert-key"

    created = await lead_client.post(url)

    assert created.status_code == 201
    key = created.json()["key"]
    assert key.startswith("fieldops_")
    assert created.json()["created_by"]["full_name"] == "Test User"
    # Nothing has used it yet, and the page can say so.
    assert created.json()["last_used_at"] is None

    stored = (await db_session.execute(select(AlertKey))).scalar_one()
    assert stored.key_hash == hash_key(key)
    # Asking again tells everything about the key except the key.
    later = await lead_client.get(url)
    assert later.json() == {k: v for k, v in created.json().items() if k != "key"}
    assert key not in later.text


async def test_no_two_keys_are_the_same(lead_client: AsyncClient) -> None:
    keys = set()
    for slug in ("checkout-api", "orders-db"):
        url = f"{SERVICES}/{await make_service(lead_client, slug)}/alert-key"
        keys |= {(await lead_client.post(url)).json()["key"] for _ in range(3)}

    assert len(keys) == 6


async def test_a_new_key_replaces_the_old_one(
    lead_client: AsyncClient, db_session: AsyncSession
) -> None:
    url = f"{SERVICES}/{await make_service(lead_client)}/alert-key"
    await lead_client.post(url)

    second = (await lead_client.post(url)).json()["key"]

    stored = (await db_session.execute(select(AlertKey.key_hash))).scalars().all()
    assert stored == [hash_key(second)]


async def test_a_key_can_be_removed(lead_client: AsyncClient) -> None:
    url = f"{SERVICES}/{await make_service(lead_client)}/alert-key"
    await lead_client.post(url)

    assert (await lead_client.delete(url)).status_code == 204

    none = await lead_client.get(url)
    assert (none.status_code, none.json()) == (200, None)
    # Twice is fine. It is gone, which is what was asked for.
    assert (await lead_client.delete(url)).status_code == 204


async def test_an_engineer_sees_whether_alerts_are_connected_and_changes_nothing(
    lead_client: AsyncClient, db_session: AsyncSession
) -> None:
    url = f"{SERVICES}/{await make_service(lead_client)}/alert-key"
    await lead_client.post(url)
    engineer = await make_client_for_role(lead_client, db_session, UserRole.ENGINEER)

    assert (await engineer.get(url)).json()["last_used_at"] is None
    assert (await engineer.post(url)).status_code == 403
    assert (await engineer.delete(url)).status_code == 403


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
async def test_an_unknown_service_is_a_404(
    lead_client: AsyncClient, method: str
) -> None:
    response = await lead_client.request(method, f"{SERVICES}/999999/alert-key")

    assert response.status_code == 404


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
async def test_a_stranger_gets_nowhere(api_client: AsyncClient, method: str) -> None:
    response = await api_client.request(method, f"{SERVICES}/1/alert-key")

    assert response.status_code == 401


async def test_a_retired_service_does_not_get_a_key(lead_client: AsyncClient) -> None:
    service_id = await make_service(lead_client)
    await lead_client.patch(
        f"{SERVICES}/{service_id}/status", json={"status": "retired"}
    )

    response = await lead_client.post(f"{SERVICES}/{service_id}/alert-key")

    assert response.status_code == 422


# --- The one for the demo ---------------------------------------------------


async def seed_key(session: AsyncSession) -> None:
    somebody = (await session.execute(select(User).limit(1))).scalar_one()
    await seed.add_alert_key(session, created_by=somebody)


async def test_the_demo_script_fits_the_demo_data(
    lead_client: AsyncClient, db_session: AsyncSession
) -> None:
    service_id = await make_service(lead_client, "kubernetes")
    await seed_key(db_session)

    response = await lead_client.post(
        "/api/v1/alerts",
        json=send_alert.message(send_alert.parse([])),
        headers=auth_header(send_alert.DEMO_KEY),
    )

    assert response.json()["outcome"] == "opened"
    incidents = await lead_client.get(f"{SERVICES}/{service_id}/incidents")
    assert incidents.json()["total"] == 1


async def test_loading_the_demo_data_again_leaves_a_real_key_alone(
    lead_client: AsyncClient, db_session: AsyncSession
) -> None:
    """A monitoring system would be locked out, and nobody would know why."""
    url = f"{SERVICES}/{await make_service(lead_client, 'kubernetes')}/alert-key"
    key = (await lead_client.post(url)).json()["key"]

    await seed_key(db_session)

    stored = (await db_session.execute(select(AlertKey.key_hash))).scalars().all()
    assert stored == [hash_key(key)]


async def test_a_demo_service_that_was_deleted_gets_no_key(
    lead_client: AsyncClient, db_session: AsyncSession
) -> None:
    service_id = await make_service(lead_client, "kubernetes")
    await lead_client.delete(f"{SERVICES}/{service_id}")

    await seed_key(db_session)

    assert (await db_session.execute(select(AlertKey))).first() is None
