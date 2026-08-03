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
    supervisor_client: AsyncClient,
) -> None:
    response = await supervisor_client.post(ASSETS, json=payload())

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
    supervisor_client: AsyncClient,
) -> None:
    """Normalisation happens at the boundary, once.

    Without it, 'pump-014' and 'PUMP-014' would both satisfy the UNIQUE
    constraint and users would see phantom duplicates of the same equipment.
    """
    response = await supervisor_client.post(ASSETS, json=payload(tag="  pump-014  "))

    assert response.status_code == 201
    assert response.json()["tag"] == "PUMP-014"


async def test_create_rejects_a_duplicate_tag_with_409(
    supervisor_client: AsyncClient,
) -> None:
    await supervisor_client.post(ASSETS, json=payload())
    response = await supervisor_client.post(ASSETS, json=payload())

    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "conflict"
    assert body["error"]["details"]["field"] == "tag"


async def test_create_rejects_an_invalid_asset_type_with_422(
    supervisor_client: AsyncClient,
) -> None:
    """Schema validation failure. 422, not 400: the JSON parsed fine, it
    just violated the contract."""
    response = await supervisor_client.post(ASSETS, json=payload(asset_type="banana"))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_create_rejects_a_missing_required_field_with_422(
    supervisor_client: AsyncClient,
) -> None:
    body = payload()
    del body["tag"]

    response = await supervisor_client.post(ASSETS, json=body)

    assert response.status_code == 422
    fields = [d["field"] for d in response.json()["error"]["details"]]
    assert "tag" in fields


async def test_create_ignores_client_supplied_id(
    supervisor_client: AsyncClient,
) -> None:
    """MASS ASSIGNMENT GUARD.

    AssetCreate has no `id` field, so an id in the payload cannot reach the
    model. If this ever fails, a client can choose its own primary keys —
    and overwrite other people's rows.
    """
    response = await supervisor_client.post(ASSETS, json=payload(id=999999))

    assert response.status_code == 201
    assert response.json()["id"] != 999999


# --- Read -------------------------------------------------------------------


async def test_get_returns_the_asset(supervisor_client: AsyncClient) -> None:
    created = (await supervisor_client.post(ASSETS, json=payload())).json()

    response = await supervisor_client.get(f"{ASSETS}/{created['id']}")

    assert response.status_code == 200
    assert response.json()["tag"] == "PUMP-014"


async def test_get_returns_404_for_a_missing_asset(
    supervisor_client: AsyncClient,
) -> None:
    """Proves the domain exception reached the HTTP layer correctly.

    The service raised NotFoundError, which knows nothing about HTTP.
    app/api/errors.py turned it into a 404. That translation is the thing
    under test.
    """
    response = await supervisor_client.get(f"{ASSETS}/999999")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


async def test_get_rejects_a_non_positive_id_with_422(
    supervisor_client: AsyncClient,
) -> None:
    """Path validation runs before the handler — no database query happens."""
    assert (await supervisor_client.get(f"{ASSETS}/0")).status_code == 422


async def test_error_body_does_not_leak_infrastructure(
    supervisor_client: AsyncClient,
) -> None:
    """A 404 must not describe our stack."""
    text = (await supervisor_client.get(f"{ASSETS}/999999")).text.lower()

    for leak in ("traceback", "sqlalchemy", "asyncpg", "select", "5433"):
        assert leak not in text


# --- List and pagination ----------------------------------------------------


async def test_list_returns_a_page_envelope(supervisor_client: AsyncClient) -> None:
    """A bare array would have nowhere to put `total` — or a cursor later."""
    for i in range(3):
        await supervisor_client.post(ASSETS, json=payload(tag=f"PUMP-{i:03d}"))

    body = (await supervisor_client.get(ASSETS)).json()

    assert set(body) == {"items", "total", "limit", "offset"}
    assert body["total"] == 3
    assert len(body["items"]) == 3


async def test_list_paginates(supervisor_client: AsyncClient) -> None:
    for i in range(5):
        await supervisor_client.post(ASSETS, json=payload(tag=f"PUMP-{i:03d}"))

    page = (await supervisor_client.get(f"{ASSETS}?limit=2&offset=0")).json()

    assert len(page["items"]) == 2
    # `total` reports ALL matching rows, not the page size. Clients need it
    # to render "showing 1-2 of 5".
    assert page["total"] == 5


async def test_list_pages_do_not_overlap(supervisor_client: AsyncClient) -> None:
    """Guards the ORDER BY in the repository.

    Without a deterministic sort, Postgres may return rows in any order and
    that order can differ between queries — so page 2 can repeat or skip
    rows from page 1. This test fails if someone removes the order_by.
    """
    for i in range(6):
        await supervisor_client.post(ASSETS, json=payload(tag=f"PUMP-{i:03d}"))

    first = (await supervisor_client.get(f"{ASSETS}?limit=3&offset=0")).json()["items"]
    second = (await supervisor_client.get(f"{ASSETS}?limit=3&offset=3")).json()["items"]

    assert {a["id"] for a in first}.isdisjoint({a["id"] for a in second})


async def test_list_rejects_an_oversized_limit(supervisor_client: AsyncClient) -> None:
    """DoS guard. Without le=100, ?limit=10000000 asks the database to
    materialise the whole table into memory."""
    assert (await supervisor_client.get(f"{ASSETS}?limit=100000")).status_code == 422


async def test_list_filters_by_type(supervisor_client: AsyncClient) -> None:
    await supervisor_client.post(ASSETS, json=payload(tag="PUMP-001"))
    await supervisor_client.post(
        ASSETS, json=payload(tag="VALVE-001", asset_type="valve")
    )

    body = (await supervisor_client.get(f"{ASSETS}?asset_type=valve")).json()

    assert body["total"] == 1
    assert body["items"][0]["tag"] == "VALVE-001"


async def test_list_search_matches_tag_or_name_case_insensitively(
    supervisor_client: AsyncClient,
) -> None:
    await supervisor_client.post(ASSETS, json=payload(tag="PUMP-001", name="Feed Pump"))
    await supervisor_client.post(
        ASSETS, json=payload(tag="VALVE-001", name="Relief Valve")
    )

    body = (await supervisor_client.get(f"{ASSETS}?search=relief")).json()

    assert body["total"] == 1
    assert body["items"][0]["tag"] == "VALVE-001"


# --- Update -----------------------------------------------------------------


async def test_patch_updates_only_the_supplied_fields(
    supervisor_client: AsyncClient,
) -> None:
    created = (
        await supervisor_client.post(ASSETS, json=payload(manufacturer="Grundfos"))
    ).json()

    response = await supervisor_client.patch(
        f"{ASSETS}/{created['id']}", json={"location": "Building 7"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["location"] == "Building 7"
    assert body["manufacturer"] == "Grundfos"   # NOT wiped
    assert body["name"] == "Feed Pump A"        # NOT wiped


async def test_patch_rejects_unknown_fields(supervisor_client: AsyncClient) -> None:
    """extra="forbid" on AssetUpdate.

    Silently ignoring an unknown field is worse than rejecting it: a client
    with a typo believes the update worked and finds out much later that it
    did not.
    """
    created = (await supervisor_client.post(ASSETS, json=payload())).json()

    response = await supervisor_client.patch(
        f"{ASSETS}/{created['id']}", json={"nmae": "typo"}
    )

    assert response.status_code == 422


async def test_patch_cannot_change_the_tag(supervisor_client: AsyncClient) -> None:
    """`tag` is physical identity and is absent from AssetUpdate."""
    created = (await supervisor_client.post(ASSETS, json=payload())).json()

    response = await supervisor_client.patch(
        f"{ASSETS}/{created['id']}", json={"tag": "HACKED-001"}
    )

    assert response.status_code == 422


async def test_patch_returns_404_for_a_missing_asset(
    supervisor_client: AsyncClient,
) -> None:
    response = await supervisor_client.patch(f"{ASSETS}/999999", json={"name": "X"})

    assert response.status_code == 404


# --- Delete -----------------------------------------------------------------


async def test_delete_returns_204_with_no_body(supervisor_client: AsyncClient) -> None:
    created = (await supervisor_client.post(ASSETS, json=payload())).json()

    response = await supervisor_client.delete(f"{ASSETS}/{created['id']}")

    assert response.status_code == 204
    assert response.content == b""


async def test_delete_actually_removes_the_asset(
    supervisor_client: AsyncClient,
) -> None:
    created = (await supervisor_client.post(ASSETS, json=payload())).json()
    await supervisor_client.delete(f"{ASSETS}/{created['id']}")

    assert (await supervisor_client.get(f"{ASSETS}/{created['id']}")).status_code == 404


async def test_delete_returns_404_for_a_missing_asset(
    supervisor_client: AsyncClient,
) -> None:
    assert (await supervisor_client.delete(f"{ASSETS}/999999")).status_code == 404


# --- Soft delete ------------------------------------------------------------


async def test_deleted_asset_disappears_from_the_list(
    supervisor_client: AsyncClient,
) -> None:
    created = (await supervisor_client.post(ASSETS, json=payload())).json()
    await supervisor_client.delete(f"{ASSETS}/{created['id']}")

    assert (await supervisor_client.get(ASSETS)).json()["total"] == 0


async def test_tag_can_be_reused_after_deletion(supervisor_client: AsyncClient) -> None:
    """THE TEST THAT JUSTIFIES THE PARTIAL UNIQUE INDEX.

    With a plain UNIQUE(tag), the soft-deleted row would still occupy the tag
    and this second POST would 409 against a row the user cannot see and
    believes they deleted. It looks like a database bug and is impossible to
    explain to anyone.

    The partial index — UNIQUE (tag) WHERE deleted_at IS NULL — excludes dead
    rows, so the tag is genuinely free again.
    """
    first = (await supervisor_client.post(ASSETS, json=payload(tag="PUMP-014"))).json()
    await supervisor_client.delete(f"{ASSETS}/{first['id']}")

    response = await supervisor_client.post(ASSETS, json=payload(tag="PUMP-014"))

    assert response.status_code == 201
    assert response.json()["id"] != first["id"]


async def test_restore_brings_the_asset_back(supervisor_client: AsyncClient) -> None:
    created = (await supervisor_client.post(ASSETS, json=payload())).json()
    await supervisor_client.delete(f"{ASSETS}/{created['id']}")

    response = await supervisor_client.post(f"{ASSETS}/{created['id']}/restore")

    assert response.status_code == 200
    assert (await supervisor_client.get(f"{ASSETS}/{created['id']}")).status_code == 200


async def test_restore_conflicts_when_the_tag_was_reused(
    supervisor_client: AsyncClient,
) -> None:
    """Deleting frees the tag; someone takes it; restoring must now 409.

    Without this check the database would raise a duplicate-key error the
    client cannot interpret.
    """
    first = (await supervisor_client.post(ASSETS, json=payload(tag="PUMP-014"))).json()
    await supervisor_client.delete(f"{ASSETS}/{first['id']}")
    await supervisor_client.post(ASSETS, json=payload(tag="PUMP-014"))

    response = await supervisor_client.post(f"{ASSETS}/{first['id']}/restore")

    assert response.status_code == 409
    assert response.json()["error"]["details"]["field"] == "tag"


async def test_restoring_a_live_asset_is_a_no_op(
    supervisor_client: AsyncClient,
) -> None:
    """Idempotent, so a client can retry a request that timed out."""
    created = (await supervisor_client.post(ASSETS, json=payload())).json()

    response = await supervisor_client.post(f"{ASSETS}/{created['id']}/restore")

    assert response.status_code == 200
    assert response.json()["id"] == created["id"]


async def test_deleted_at_is_never_exposed(
    supervisor_client: AsyncClient,
) -> None:
    """AssetRead does not declare deleted_at, so it cannot leak.

    Soft-delete bookkeeping is an implementation detail. Exposing it would
    tell clients about rows they are not entitled to know exist.
    """
    body = (await supervisor_client.post(ASSETS, json=payload())).json()

    assert "deleted_at" not in body


# --- Status transitions -----------------------------------------------------


async def test_status_can_move_to_under_maintenance(
    supervisor_client: AsyncClient,
) -> None:
    created = (await supervisor_client.post(ASSETS, json=payload())).json()

    response = await supervisor_client.patch(
        f"{ASSETS}/{created['id']}/status",
        json={"status": "under_maintenance", "reason": "bearing noise"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "under_maintenance"


async def test_decommissioned_is_terminal(supervisor_client: AsyncClient) -> None:
    """422, not 400 and not 409.

    The payload is syntactically perfect and every field is individually
    valid. The operation is forbidden by a DOMAIN RULE that no database
    constraint could express — which is exactly what BusinessRuleError and
    422 are for.
    """
    created = (await supervisor_client.post(ASSETS, json=payload())).json()
    await supervisor_client.patch(
        f"{ASSETS}/{created['id']}/status", json={"status": "decommissioned"}
    )

    response = await supervisor_client.patch(
        f"{ASSETS}/{created['id']}/status", json={"status": "operational"}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "business_rule_violation"


async def test_generic_patch_still_cannot_change_status(
    supervisor_client: AsyncClient,
) -> None:
    """The state machine must not be bypassable through the generic update.

    `status` is absent from AssetUpdate, and extra="forbid" rejects it. If
    someone ever adds it back, this test fails — which is the point.
    """
    created = (await supervisor_client.post(ASSETS, json=payload())).json()

    response = await supervisor_client.patch(
        f"{ASSETS}/{created['id']}", json={"status": "decommissioned"}
    )

    assert response.status_code == 422


# --- Sorting ----------------------------------------------------------------


async def test_sort_by_tag_ascending(supervisor_client: AsyncClient) -> None:
    for tag in ("PUMP-003", "PUMP-001", "PUMP-002"):
        await supervisor_client.post(ASSETS, json=payload(tag=tag))

    body = (await supervisor_client.get(f"{ASSETS}?sort_by=tag&sort_order=asc")).json()

    assert [a["tag"] for a in body["items"]] == [
        "PUMP-001",
        "PUMP-002",
        "PUMP-003",
    ]


async def test_sort_by_tag_descending(supervisor_client: AsyncClient) -> None:
    for tag in ("PUMP-001", "PUMP-003", "PUMP-002"):
        await supervisor_client.post(ASSETS, json=payload(tag=tag))

    body = (await supervisor_client.get(f"{ASSETS}?sort_by=tag&sort_order=desc")).json()

    assert [a["tag"] for a in body["items"]] == [
        "PUMP-003",
        "PUMP-002",
        "PUMP-001",
    ]


async def test_unknown_sort_field_is_rejected(supervisor_client: AsyncClient) -> None:
    """Allowlist enforcement, before any query is built."""
    response = await supervisor_client.get(f"{ASSETS}?sort_by=notes")

    assert response.status_code == 422


async def test_sort_field_cannot_be_used_for_injection(
    supervisor_client: AsyncClient,
) -> None:
    """THE SECURITY TEST.

    ORDER BY takes an IDENTIFIER, and no database accepts a bound parameter
    in that position — so there is no "just parameterise it" defence. An
    allowlist is the only correct answer, and an Enum is an allowlist that
    FastAPI enforces before our code runs.

    Each of these would be catastrophic under string interpolation. All of
    them must be a boring 422.
    """
    for attack in (
        "tag; DROP TABLE assets --",
        "tag UNION SELECT 1",
        "(SELECT 1)",
        "tag--",
    ):
        response = await supervisor_client.get(f"{ASSETS}?sort_by={attack}")
        assert response.status_code == 422, f"not rejected: {attack!r}"

    # And the table is still there.
    assert (await supervisor_client.get(ASSETS)).status_code == 200


async def test_sorting_by_a_non_unique_column_still_paginates_stably(
    supervisor_client: AsyncClient,
) -> None:
    """Guards the id tiebreaker in _apply_sort.

    Every asset here has the same status, so sorting by status leaves them
    all tied. SQL promises nothing about the order of tied rows, and Postgres
    genuinely returns them differently between calls — so without the
    tiebreaker, page 2 could repeat rows from page 1.
    """
    for i in range(6):
        await supervisor_client.post(ASSETS, json=payload(tag=f"PUMP-{i:03d}"))

    query = f"{ASSETS}?sort_by=status&sort_order=asc"
    first = (await supervisor_client.get(f"{query}&limit=3&offset=0")).json()["items"]
    second = (await supervisor_client.get(f"{query}&limit=3&offset=3")).json()["items"]

    assert {a["id"] for a in first}.isdisjoint({a["id"] for a in second})


# --- Authorization ----------------------------------------------------------


async def test_unauthenticated_requests_are_rejected(
    api_client: AsyncClient,
) -> None:
    """Every asset endpoint requires a token. 401, not 403.

    401 means "who are you?"; 403 means "I know who you are, and no".
    Retrying after logging in fixes a 401 and never fixes a 403.
    """
    assert (await api_client.get(ASSETS)).status_code == 401
    assert (await api_client.post(ASSETS, json=payload())).status_code == 401
    assert (await api_client.get(f"{ASSETS}/1")).status_code == 401
    assert (await api_client.delete(f"{ASSETS}/1")).status_code == 401


async def test_technician_can_read_assets(
    technician_client: AsyncClient,
) -> None:
    """Field technicians look assets up constantly. Reading is their job."""
    assert (await technician_client.get(ASSETS)).status_code == 200


async def test_technician_cannot_create_assets(
    technician_client: AsyncClient,
) -> None:
    """403. Authenticated, correct payload, insufficient role."""
    response = await technician_client.post(ASSETS, json=payload())

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "permission_denied"


async def test_technician_cannot_modify_or_delete_assets(
    technician_client: AsyncClient,
    supervisor_client: AsyncClient,
) -> None:
    """Every write path, not just the obvious one.

    Checking only POST would leave PATCH, the status transition, restore and
    DELETE unguarded — and a partially-enforced permission is worse than an
    absent one, because it reads as if it were covered.

    Note both fixtures share the underlying client object, so the supervisor
    header is applied last; the asset is created first, then the technician
    header replaces it.
    """
    created = (await supervisor_client.post(ASSETS, json=payload())).json()
    asset_id = created["id"]

    # Re-apply the technician's credentials after the supervisor's setup.
    from tests.conftest import auth_header, login

    tokens = await login(technician_client, "technician@example.com")
    technician_client.headers.update(auth_header(tokens["access_token"]))

    assert (
        await technician_client.patch(
            f"{ASSETS}/{asset_id}", json={"location": "Elsewhere"}
        )
    ).status_code == 403
    assert (
        await technician_client.patch(
            f"{ASSETS}/{asset_id}/status", json={"status": "decommissioned"}
        )
    ).status_code == 403
    assert (
        await technician_client.post(f"{ASSETS}/{asset_id}/restore")
    ).status_code == 403
    assert (
        await technician_client.delete(f"{ASSETS}/{asset_id}")
    ).status_code == 403


async def test_admin_can_write_assets(admin_client: AsyncClient) -> None:
    """Admins are listed explicitly on the write endpoints.

    Roles are never compared by ordering — `if role >= SUPERVISOR` would
    break silently the moment a role is inserted into the middle of the enum.
    This test is what proves ADMIN was actually included in the list.
    """
    assert (await admin_client.post(ASSETS, json=payload())).status_code == 201


# --- Isolation --------------------------------------------------------------


async def test_each_test_starts_with_an_empty_table(
    supervisor_client: AsyncClient,
) -> None:
    """Proves the transactional rollback fixture works.

    Every test above created assets. If any of that data survived, this
    would fail. A suite whose tests can see each other's writes produces
    failures that depend on execution order — the worst kind to debug.
    """
    assert (await supervisor_client.get(ASSETS)).json()["total"] == 0
