"""End-to-end tests for the assets API.

These run against a REAL PostgreSQL, through the real router, service,
repository and ORM. Only the transaction is special: every write is rolled
back when the test ends, so tests cannot see each other's data.

Marked `integration` because they need Docker. Run just the fast suite with:

    pytest -m "not integration"
"""

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.integration

ASSETS = "/api/v1/assets"


def payload(tag: str = "PUMP-014", **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "tag": tag,
        "name": "Feed Pump A",
        "asset_type": "pump",
        "location": "Building 4 / Pump House",
    }
    body.update(overrides)
    return body


# --- Create -----------------------------------------------------------------


async def test_create_returns_201_and_the_created_asset(
    api_client: AsyncClient,
) -> None:
    response = await api_client.post(ASSETS, json=payload())

    # 201, not 200. "A new resource now exists" is a different fact from
    # "your request succeeded", and clients and caches treat them differently.
    assert response.status_code == 201

    body = response.json()
    assert body["tag"] == "PUMP-014"
    assert body["id"] > 0
    # Server-owned defaults, none of which the client supplied.
    assert body["status"] == "operational"
    assert body["criticality"] == "medium"
    assert body["created_at"] is not None


async def test_create_normalises_the_tag_to_uppercase(
    api_client: AsyncClient,
) -> None:
    """Normalisation happens at the boundary, once.

    Without it, 'pump-014' and 'PUMP-014' would both satisfy the UNIQUE
    constraint and users would see phantom duplicates of the same equipment.
    """
    response = await api_client.post(ASSETS, json=payload(tag="  pump-014  "))

    assert response.status_code == 201
    assert response.json()["tag"] == "PUMP-014"


async def test_create_rejects_a_duplicate_tag_with_409(
    api_client: AsyncClient,
) -> None:
    await api_client.post(ASSETS, json=payload())
    response = await api_client.post(ASSETS, json=payload())

    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "conflict"
    assert body["error"]["details"]["field"] == "tag"


async def test_create_rejects_an_invalid_asset_type_with_422(
    api_client: AsyncClient,
) -> None:
    """Schema validation failure. 422, not 400: the JSON parsed fine, it
    just violated the contract."""
    response = await api_client.post(ASSETS, json=payload(asset_type="banana"))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_create_rejects_a_missing_required_field_with_422(
    api_client: AsyncClient,
) -> None:
    body = payload()
    del body["tag"]

    response = await api_client.post(ASSETS, json=body)

    assert response.status_code == 422
    fields = [d["field"] for d in response.json()["error"]["details"]]
    assert "tag" in fields


async def test_create_ignores_client_supplied_id(api_client: AsyncClient) -> None:
    """MASS ASSIGNMENT GUARD.

    AssetCreate has no `id` field, so an id in the payload cannot reach the
    model. If this ever fails, a client can choose its own primary keys —
    and overwrite other people's rows.
    """
    response = await api_client.post(ASSETS, json=payload(id=999999))

    assert response.status_code == 201
    assert response.json()["id"] != 999999


# --- Read -------------------------------------------------------------------


async def test_get_returns_the_asset(api_client: AsyncClient) -> None:
    created = (await api_client.post(ASSETS, json=payload())).json()

    response = await api_client.get(f"{ASSETS}/{created['id']}")

    assert response.status_code == 200
    assert response.json()["tag"] == "PUMP-014"


async def test_get_returns_404_for_a_missing_asset(
    api_client: AsyncClient,
) -> None:
    """Proves the domain exception reached the HTTP layer correctly.

    The service raised NotFoundError, which knows nothing about HTTP.
    app/api/errors.py turned it into a 404. That translation is the thing
    under test.
    """
    response = await api_client.get(f"{ASSETS}/999999")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


async def test_get_rejects_a_non_positive_id_with_422(
    api_client: AsyncClient,
) -> None:
    """Path validation runs before the handler — no database query happens."""
    assert (await api_client.get(f"{ASSETS}/0")).status_code == 422


async def test_error_body_does_not_leak_infrastructure(
    api_client: AsyncClient,
) -> None:
    """A 404 must not describe our stack."""
    text = (await api_client.get(f"{ASSETS}/999999")).text.lower()

    for leak in ("traceback", "sqlalchemy", "asyncpg", "select", "5433"):
        assert leak not in text


# --- List and pagination ----------------------------------------------------


async def test_list_returns_a_page_envelope(api_client: AsyncClient) -> None:
    """A bare array would have nowhere to put `total` — or a cursor later."""
    for i in range(3):
        await api_client.post(ASSETS, json=payload(tag=f"PUMP-{i:03d}"))

    body = (await api_client.get(ASSETS)).json()

    assert set(body) == {"items", "total", "limit", "offset"}
    assert body["total"] == 3
    assert len(body["items"]) == 3


async def test_list_paginates(api_client: AsyncClient) -> None:
    for i in range(5):
        await api_client.post(ASSETS, json=payload(tag=f"PUMP-{i:03d}"))

    page = (await api_client.get(f"{ASSETS}?limit=2&offset=0")).json()

    assert len(page["items"]) == 2
    # `total` reports ALL matching rows, not the page size. Clients need it
    # to render "showing 1-2 of 5".
    assert page["total"] == 5


async def test_list_pages_do_not_overlap(api_client: AsyncClient) -> None:
    """Guards the ORDER BY in the repository.

    Without a deterministic sort, Postgres may return rows in any order and
    that order can differ between queries — so page 2 can repeat or skip
    rows from page 1. This test fails if someone removes the order_by.
    """
    for i in range(6):
        await api_client.post(ASSETS, json=payload(tag=f"PUMP-{i:03d}"))

    first = (await api_client.get(f"{ASSETS}?limit=3&offset=0")).json()["items"]
    second = (await api_client.get(f"{ASSETS}?limit=3&offset=3")).json()["items"]

    assert {a["id"] for a in first}.isdisjoint({a["id"] for a in second})


async def test_list_rejects_an_oversized_limit(api_client: AsyncClient) -> None:
    """DoS guard. Without le=100, ?limit=10000000 asks the database to
    materialise the whole table into memory."""
    assert (await api_client.get(f"{ASSETS}?limit=100000")).status_code == 422


async def test_list_filters_by_type(api_client: AsyncClient) -> None:
    await api_client.post(ASSETS, json=payload(tag="PUMP-001"))
    await api_client.post(
        ASSETS, json=payload(tag="VALVE-001", asset_type="valve")
    )

    body = (await api_client.get(f"{ASSETS}?asset_type=valve")).json()

    assert body["total"] == 1
    assert body["items"][0]["tag"] == "VALVE-001"


async def test_list_search_matches_tag_or_name_case_insensitively(
    api_client: AsyncClient,
) -> None:
    await api_client.post(ASSETS, json=payload(tag="PUMP-001", name="Feed Pump"))
    await api_client.post(
        ASSETS, json=payload(tag="VALVE-001", name="Relief Valve")
    )

    body = (await api_client.get(f"{ASSETS}?search=relief")).json()

    assert body["total"] == 1
    assert body["items"][0]["tag"] == "VALVE-001"


# --- Update -----------------------------------------------------------------


async def test_patch_updates_only_the_supplied_fields(
    api_client: AsyncClient,
) -> None:
    created = (
        await api_client.post(ASSETS, json=payload(manufacturer="Grundfos"))
    ).json()

    response = await api_client.patch(
        f"{ASSETS}/{created['id']}", json={"location": "Building 7"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["location"] == "Building 7"
    assert body["manufacturer"] == "Grundfos"   # NOT wiped
    assert body["name"] == "Feed Pump A"        # NOT wiped


async def test_patch_rejects_unknown_fields(api_client: AsyncClient) -> None:
    """extra="forbid" on AssetUpdate.

    Silently ignoring an unknown field is worse than rejecting it: a client
    with a typo believes the update worked and finds out much later that it
    did not.
    """
    created = (await api_client.post(ASSETS, json=payload())).json()

    response = await api_client.patch(
        f"{ASSETS}/{created['id']}", json={"nmae": "typo"}
    )

    assert response.status_code == 422


async def test_patch_cannot_change_the_tag(api_client: AsyncClient) -> None:
    """`tag` is physical identity and is absent from AssetUpdate."""
    created = (await api_client.post(ASSETS, json=payload())).json()

    response = await api_client.patch(
        f"{ASSETS}/{created['id']}", json={"tag": "HACKED-001"}
    )

    assert response.status_code == 422


async def test_patch_returns_404_for_a_missing_asset(
    api_client: AsyncClient,
) -> None:
    response = await api_client.patch(f"{ASSETS}/999999", json={"name": "X"})

    assert response.status_code == 404


# --- Delete -----------------------------------------------------------------


async def test_delete_returns_204_with_no_body(api_client: AsyncClient) -> None:
    created = (await api_client.post(ASSETS, json=payload())).json()

    response = await api_client.delete(f"{ASSETS}/{created['id']}")

    assert response.status_code == 204
    assert response.content == b""


async def test_delete_actually_removes_the_asset(
    api_client: AsyncClient,
) -> None:
    created = (await api_client.post(ASSETS, json=payload())).json()
    await api_client.delete(f"{ASSETS}/{created['id']}")

    assert (await api_client.get(f"{ASSETS}/{created['id']}")).status_code == 404


async def test_delete_returns_404_for_a_missing_asset(
    api_client: AsyncClient,
) -> None:
    assert (await api_client.delete(f"{ASSETS}/999999")).status_code == 404


# --- Isolation --------------------------------------------------------------


async def test_each_test_starts_with_an_empty_table(
    api_client: AsyncClient,
) -> None:
    """Proves the transactional rollback fixture works.

    Every test above created assets. If any of that data survived, this
    would fail. A suite whose tests can see each other's writes produces
    failures that depend on execution order — the worst kind to debug.
    """
    assert (await api_client.get(ASSETS)).json()["total"] == 0
