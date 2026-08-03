"""End-to-end tests for inspections — relationships, eager loading, N+1.

Marked `integration`: these need real Postgres, because the whole point is
what SQL actually gets emitted.
"""

import pytest
from httpx import AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import UserRole
from tests.conftest import auth_header, create_user_directly, login

pytestmark = pytest.mark.integration

ASSETS = "/api/v1/assets"


def asset_payload(tag: str = "PUMP-014", **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "tag": tag,
        "name": "Feed Pump A",
        "asset_type": "pump",
        "location": "Building 4",
    }
    body.update(overrides)
    return body


def inspection_payload(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {"result": "pass", "findings": "All normal."}
    body.update(overrides)
    return body


async def make_asset(client: AsyncClient, tag: str = "PUMP-014") -> int:
    response = await client.post(ASSETS, json=asset_payload(tag=tag))
    assert response.status_code == 201, response.text
    return response.json()["id"]


# --- Creating inspections ---------------------------------------------------


async def test_create_inspection_returns_201(
    supervisor_client: AsyncClient,
) -> None:
    asset_id = await make_asset(supervisor_client)

    response = await supervisor_client.post(
        f"{ASSETS}/{asset_id}/inspections", json=inspection_payload()
    )

    assert response.status_code == 201
    body = response.json()
    assert body["asset_id"] == asset_id
    assert body["result"] == "pass"
    assert body["performed_at"] is not None


async def test_inspector_comes_from_the_token_not_the_body(
    supervisor_client: AsyncClient,
) -> None:
    """Identity is never taken from the request body.

    `inspector_id` is absent from InspectionCreate, and extra="forbid"
    rejects it — so a technician cannot file work under a colleague's name.
    """
    asset_id = await make_asset(supervisor_client)

    response = await supervisor_client.post(
        f"{ASSETS}/{asset_id}/inspections",
        json=inspection_payload(inspector_id=9999),
    )

    assert response.status_code == 422


async def test_technicians_may_record_inspections(
    supervisor_client: AsyncClient, db_session: AsyncSession
) -> None:
    """The one write technicians are trusted with.

    Permissions follow what people actually do: logging inspections is a
    technician's job; editing the asset register is not.
    """
    asset_id = await make_asset(supervisor_client)

    tech = await create_user_directly(
        db_session, email="tech2@example.com", role=UserRole.TECHNICIAN
    )
    tokens = await login(supervisor_client, tech.email)
    supervisor_client.headers.update(auth_header(tokens["access_token"]))

    response = await supervisor_client.post(
        f"{ASSETS}/{asset_id}/inspections", json=inspection_payload()
    )

    assert response.status_code == 201
    assert response.json()["inspector"]["id"] == tech.id


async def test_create_inspection_requires_authentication(
    api_client: AsyncClient,
) -> None:
    response = await api_client.post(
        f"{ASSETS}/1/inspections", json=inspection_payload()
    )

    assert response.status_code == 401


async def test_create_inspection_404s_for_an_unknown_asset(
    supervisor_client: AsyncClient,
) -> None:
    """404, not a 500 from a foreign-key violation.

    The service checks the asset exists before inserting, so the database
    constraint is a backstop rather than the error path.
    """
    response = await supervisor_client.post(
        f"{ASSETS}/999999/inspections", json=inspection_payload()
    )

    assert response.status_code == 404


async def test_a_soft_deleted_asset_cannot_be_inspected(
    supervisor_client: AsyncClient,
) -> None:
    """A deleted asset must behave as if it does not exist."""
    asset_id = await make_asset(supervisor_client)
    await supervisor_client.delete(f"{ASSETS}/{asset_id}")

    response = await supervisor_client.post(
        f"{ASSETS}/{asset_id}/inspections", json=inspection_payload()
    )

    assert response.status_code == 404


async def test_a_decommissioned_asset_cannot_be_inspected(
    supervisor_client: AsyncClient,
) -> None:
    """A domain rule: the equipment is physically gone. 422."""
    asset_id = await make_asset(supervisor_client)
    await supervisor_client.patch(
        f"{ASSETS}/{asset_id}/status", json={"status": "decommissioned"}
    )

    response = await supervisor_client.post(
        f"{ASSETS}/{asset_id}/inspections", json=inspection_payload()
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "business_rule_violation"


async def test_a_future_performed_at_is_rejected(
    supervisor_client: AsyncClient,
) -> None:
    """Mobile clients supply their own timestamp, so it must be validated.

    A wrong device clock would otherwise write inspections dated next year
    and silently break every 'overdue' calculation.
    """
    asset_id = await make_asset(supervisor_client)

    response = await supervisor_client.post(
        f"{ASSETS}/{asset_id}/inspections",
        json=inspection_payload(performed_at="2099-01-01T00:00:00Z"),
    )

    assert response.status_code == 422


async def test_a_failed_inspection_moves_the_asset_to_maintenance(
    supervisor_client: AsyncClient,
) -> None:
    """TWO WRITES, ONE TRANSACTION.

    An inspection recording a failure while the asset still reads
    'operational' is exactly the inconsistency transactions exist to prevent.
    """
    asset_id = await make_asset(supervisor_client)

    await supervisor_client.post(
        f"{ASSETS}/{asset_id}/inspections",
        json=inspection_payload(result="fail", findings="Bearing seized."),
    )

    asset = (await supervisor_client.get(f"{ASSETS}/{asset_id}")).json()
    assert asset["status"] == "under_maintenance"


async def test_a_passing_inspection_leaves_status_alone(
    supervisor_client: AsyncClient,
) -> None:
    """The rule must not be over-broad."""
    asset_id = await make_asset(supervisor_client)

    await supervisor_client.post(
        f"{ASSETS}/{asset_id}/inspections", json=inspection_payload()
    )

    asset = (await supervisor_client.get(f"{ASSETS}/{asset_id}")).json()
    assert asset["status"] == "operational"


# --- Reading ----------------------------------------------------------------


async def test_list_returns_newest_first(supervisor_client: AsyncClient) -> None:
    asset_id = await make_asset(supervisor_client)
    for day in ("2026-01-01", "2026-03-01", "2026-02-01"):
        await supervisor_client.post(
            f"{ASSETS}/{asset_id}/inspections",
            json=inspection_payload(performed_at=f"{day}T09:00:00Z"),
        )

    body = (
        await supervisor_client.get(f"{ASSETS}/{asset_id}/inspections")
    ).json()

    dates = [item["performed_at"][:10] for item in body["items"]]
    assert dates == ["2026-03-01", "2026-02-01", "2026-01-01"]


async def test_list_embeds_the_inspector(
    supervisor_client: AsyncClient,
) -> None:
    """Proves the relationship was EAGERLY loaded.

    With lazy="raise" on the model, serialising this would raise unless the
    repository loaded `inspector` up front. A 200 here is the proof.
    """
    asset_id = await make_asset(supervisor_client)
    await supervisor_client.post(
        f"{ASSETS}/{asset_id}/inspections", json=inspection_payload()
    )

    body = (
        await supervisor_client.get(f"{ASSETS}/{asset_id}/inspections")
    ).json()

    inspector = body["items"][0]["inspector"]
    assert set(inspector) == {"id", "full_name"}


async def test_inspector_summary_does_not_leak_email_or_role(
    supervisor_client: AsyncClient,
) -> None:
    """InspectorSummary, not UserRead.

    A technician browsing inspection history has no need for a colleague's
    email address. Expose the minimum each context requires rather than
    reusing whatever schema already exists.
    """
    asset_id = await make_asset(supervisor_client)
    await supervisor_client.post(
        f"{ASSETS}/{asset_id}/inspections", json=inspection_payload()
    )

    text = (
        await supervisor_client.get(f"{ASSETS}/{asset_id}/inspections")
    ).text

    assert "supervisor@example.com" not in text
    assert "is_active" not in text


async def test_list_filters_by_result(supervisor_client: AsyncClient) -> None:
    asset_id = await make_asset(supervisor_client)
    await supervisor_client.post(
        f"{ASSETS}/{asset_id}/inspections", json=inspection_payload()
    )
    await supervisor_client.post(
        f"{ASSETS}/{asset_id}/inspections",
        json=inspection_payload(result="needs_attention"),
    )

    body = (
        await supervisor_client.get(
            f"{ASSETS}/{asset_id}/inspections?result=needs_attention"
        )
    ).json()

    assert body["total"] == 1
    assert body["items"][0]["result"] == "needs_attention"


async def test_list_404s_for_an_unknown_asset(
    supervisor_client: AsyncClient,
) -> None:
    """404, not an empty page.

    'This asset has no inspections' and 'there is no such asset' are
    different answers, and clients act on them differently.
    """
    response = await supervisor_client.get(f"{ASSETS}/999999/inspections")

    assert response.status_code == 404


async def test_get_one_inspection(supervisor_client: AsyncClient) -> None:
    asset_id = await make_asset(supervisor_client)
    created = (
        await supervisor_client.post(
            f"{ASSETS}/{asset_id}/inspections", json=inspection_payload()
        )
    ).json()

    response = await supervisor_client.get(f"/api/v1/inspections/{created['id']}")

    assert response.status_code == 200
    assert response.json()["id"] == created["id"]


# --- The N+1 problem, measured ----------------------------------------------


async def test_listing_inspections_does_not_emit_a_query_per_row(
    supervisor_client: AsyncClient, db_session: AsyncSession
) -> None:
    """THE N+1 TEST, and the reason this file needs a real database.

    Twenty inspections, each rendering its inspector. The naive
    implementation lazy-loads `inspection.inspector` during serialisation:
    one query for the page plus twenty for the inspectors — 21 round trips
    where 2 will do.

    In development with three rows nobody notices. In production with a full
    page it is 100ms of pure waiting, and it grows linearly with the page
    size you were told was safe.

    We count the SELECTs the engine actually emits. An assertion on behaviour
    ("it works") could never catch this; only an assertion on the MECHANISM
    can. Same technique as the timing-defence test.
    """
    asset_id = await make_asset(supervisor_client)
    for i in range(20):
        await supervisor_client.post(
            f"{ASSETS}/{asset_id}/inspections",
            json=inspection_payload(findings=f"Check {i}"),
        )

    selects: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    # get_bind() returns a CONNECTION here, not an Engine — the db_session
    # fixture binds the session to a single connection, because that is what
    # makes the per-test rollback isolation work. The first version of this
    # test called `.sync_engine` on it and crashed with AttributeError:
    # instrumentation written for an engine-bound session the fixture
    # deliberately does not use.
    #
    # SQLAlchemy's connection events accept a Connection target directly,
    # which is also more precise: we observe exactly this test's connection,
    # not everything the engine does.
    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", record)
    try:
        response = await supervisor_client.get(
            f"{ASSETS}/{asset_id}/inspections?limit=20"
        )
    finally:
        event.remove(bind, "before_cursor_execute", record)

    assert response.status_code == 200
    assert len(response.json()["items"]) == 20

    # Expected: the user lookup for auth, the asset existence check, the
    # inspections page, the selectinload for inspectors, and the count.
    # The exact number matters less than the SHAPE: it must not scale with
    # the number of rows returned.
    assert len(selects) < 10, (
        f"{len(selects)} SELECTs for 20 rows — this looks like an N+1. "
        f"Statements:\n" + "\n".join(s[:120] for s in selects)
    )
