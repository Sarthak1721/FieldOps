"""End-to-end tests for the services API.

These run against a REAL PostgreSQL, through the real router, service,
repository and ORM. Only the transaction is special: every write is rolled
back when the test ends, so tests cannot see each other's data.

Marked `integration` because they need Docker. Run just the fast suite with:

    pytest -m "not integration"
"""

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.integration

SERVICES = "/api/v1/services"


def payload(slug: str = "checkout-api", **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "slug": slug,
        "name": "Checkout API",
        "service_type": "api",
        "team": "Payments",
    }
    body.update(overrides)
    return body


# --- Create -----------------------------------------------------------------


async def test_create_returns_201_and_the_created_service(
    lead_client: AsyncClient,
) -> None:
    response = await lead_client.post(SERVICES, json=payload())

    # 201, not 200. "A new resource now exists" is a different fact from
    # "your request succeeded", and clients and caches treat them differently.
    assert response.status_code == 201

    body = response.json()
    assert body["slug"] == "checkout-api"
    assert body["id"] > 0
    # Server-owned defaults, none of which the client supplied.
    assert body["status"] == "healthy"
    assert body["criticality"] == "medium"
    assert body["created_at"] is not None


async def test_create_normalises_the_slug_to_lowercase(
    lead_client: AsyncClient,
) -> None:
    """Normalisation happens at the boundary, once.

    Without it, 'Checkout-API' and 'checkout-api' would both satisfy the UNIQUE
    constraint and users would see phantom duplicates of the same service.
    """
    response = await lead_client.post(
        SERVICES, json=payload(slug="  Checkout-API  ")
    )

    assert response.status_code == 201
    assert response.json()["slug"] == "checkout-api"


@pytest.mark.parametrize(
    "slug", ["checkout api", "checkout_api", "-checkout", "a--b", "café", "   "]
)
async def test_create_rejects_a_slug_that_would_need_guessing(
    lead_client: AsyncClient, slug: str
) -> None:
    """Refused, not repaired. Alerts will refer to a service by this name, so
    turning "checkout api" into something else would only be found out later,
    by an alert that matches nothing."""
    response = await lead_client.post(SERVICES, json=payload(slug=slug))

    assert response.status_code == 422


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(document.cookie)",
        "data:text/html,<script>alert(1)</script>",
        "ftp://example.com",
        "example.com",
    ],
)
async def test_a_url_that_is_not_http_is_rejected(
    lead_client: AsyncClient, url: str
) -> None:
    """THE URL IS RENDERED AS A LINK, so this is a security check.

    `javascript:...` in an href runs in the browser of whoever clicks it, and
    the person who clicks is somebody else. Checked on create AND on update: a
    rule with one way round it is not a rule.
    """
    created = await lead_client.post(SERVICES, json=payload(url=url))
    assert created.status_code == 422

    service = (await lead_client.post(SERVICES, json=payload())).json()
    updated = await lead_client.patch(
        f"{SERVICES}/{service['id']}", json={"url": url}
    )
    assert updated.status_code == 422


@pytest.mark.parametrize("field", ["name", "team"])
async def test_a_blank_name_is_not_a_name(
    lead_client: AsyncClient, field: str
) -> None:
    """The name is what people click on in the list."""
    created = await lead_client.post(SERVICES, json=payload(**{field: "   "}))
    assert created.status_code == 422

    service = (await lead_client.post(SERVICES, json=payload())).json()
    url = f"{SERVICES}/{service['id']}"
    assert (await lead_client.patch(url, json={field: "   "})).status_code == 422

    trimmed = await lead_client.patch(url, json={field: "  Cards  "})
    assert trimmed.json()[field] == "Cards"


@pytest.mark.parametrize("field", ["name", "team", "service_type", "criticality"])
async def test_a_required_field_cannot_be_cleared(
    lead_client: AsyncClient, field: str
) -> None:
    """REGRESSION TEST. `null` reached the database, which refused it, and the
    client was told that something unexpected had happened."""
    service = (await lead_client.post(SERVICES, json=payload())).json()

    response = await lead_client.patch(
        f"{SERVICES}/{service['id']}", json={field: None}
    )

    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["field"] == field


@pytest.mark.parametrize(
    "path",
    [
        "/99999999999999999999",             # an id larger than a BIGINT
        "?offset=99999999999999999999",
        "?search=%00",                       # NUL, which text cannot hold
    ],
)
async def test_a_value_the_database_cannot_hold_is_not_a_500(
    lead_client: AsyncClient, path: str
) -> None:
    response = await lead_client.get(SERVICES + path)

    assert response.status_code == 422
    assert "cannot be stored" in response.json()["error"]["message"]


async def test_a_url_is_stored_exactly_as_typed(lead_client: AsyncClient) -> None:
    """The validator would add a slash to the end. The user did not."""
    response = await lead_client.post(
        SERVICES, json=payload(url="https://api.example.com")
    )

    assert response.json()["url"] == "https://api.example.com"


async def test_create_rejects_a_duplicate_slug_with_409(
    lead_client: AsyncClient,
) -> None:
    await lead_client.post(SERVICES, json=payload())
    response = await lead_client.post(SERVICES, json=payload())

    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "conflict"
    assert body["error"]["details"]["field"] == "slug"


async def test_create_rejects_an_invalid_service_type_with_422(
    lead_client: AsyncClient,
) -> None:
    """Schema validation failure. 422, not 400: the JSON parsed fine, it
    just violated the contract."""
    response = await lead_client.post(SERVICES, json=payload(service_type="banana"))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_create_rejects_a_missing_required_field_with_422(
    lead_client: AsyncClient,
) -> None:
    body = payload()
    del body["slug"]

    response = await lead_client.post(SERVICES, json=body)

    assert response.status_code == 422
    fields = [d["field"] for d in response.json()["error"]["details"]]
    assert "slug" in fields


async def test_create_ignores_client_supplied_id(
    lead_client: AsyncClient,
) -> None:
    """MASS ASSIGNMENT GUARD.

    ServiceCreate has no `id` field, so an id in the payload cannot reach the
    model. If this ever fails, a client can choose its own primary keys —
    and overwrite other people's rows.
    """
    response = await lead_client.post(SERVICES, json=payload(id=999999))

    assert response.status_code == 201
    assert response.json()["id"] != 999999


# --- Read -------------------------------------------------------------------


async def test_get_returns_the_service(lead_client: AsyncClient) -> None:
    created = (await lead_client.post(SERVICES, json=payload())).json()

    response = await lead_client.get(f"{SERVICES}/{created['id']}")

    assert response.status_code == 200
    assert response.json()["slug"] == "checkout-api"


async def test_get_returns_404_for_a_missing_service(
    lead_client: AsyncClient,
) -> None:
    """Proves the domain exception reached the HTTP layer correctly.

    The service raised NotFoundError, which knows nothing about HTTP.
    app/api/errors.py turned it into a 404. That translation is the thing
    under test.
    """
    response = await lead_client.get(f"{SERVICES}/999999")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


async def test_get_rejects_a_non_positive_id_with_422(
    lead_client: AsyncClient,
) -> None:
    """Path validation runs before the handler — no database query happens."""
    assert (await lead_client.get(f"{SERVICES}/0")).status_code == 422


async def test_error_body_does_not_leak_infrastructure(
    lead_client: AsyncClient,
) -> None:
    """A 404 must not describe our stack."""
    text = (await lead_client.get(f"{SERVICES}/999999")).text.lower()

    for leak in ("traceback", "sqlalchemy", "asyncpg", "select", "5433"):
        assert leak not in text


# --- List and pagination ----------------------------------------------------


async def test_list_returns_a_page_envelope(lead_client: AsyncClient) -> None:
    """A bare array would have nowhere to put `total` — or a cursor later."""
    for i in range(3):
        await lead_client.post(SERVICES, json=payload(slug=f"api-{i}"))

    body = (await lead_client.get(SERVICES)).json()

    assert set(body) == {"items", "total", "limit", "offset"}
    assert body["total"] == 3
    assert len(body["items"]) == 3


async def test_list_paginates(lead_client: AsyncClient) -> None:
    for i in range(5):
        await lead_client.post(SERVICES, json=payload(slug=f"api-{i}"))

    page = (await lead_client.get(f"{SERVICES}?limit=2&offset=0")).json()

    assert len(page["items"]) == 2
    # `total` reports ALL matching rows, not the page size. Clients need it
    # to render "showing 1-2 of 5".
    assert page["total"] == 5


async def test_list_pages_do_not_overlap(lead_client: AsyncClient) -> None:
    """Guards the ORDER BY in the repository.

    Without a deterministic sort, Postgres may return rows in any order and
    that order can differ between queries — so page 2 can repeat or skip
    rows from page 1. This test fails if someone removes the order_by.
    """
    for i in range(6):
        await lead_client.post(SERVICES, json=payload(slug=f"api-{i}"))

    first = (await lead_client.get(f"{SERVICES}?limit=3&offset=0")).json()["items"]
    second = (await lead_client.get(f"{SERVICES}?limit=3&offset=3")).json()["items"]

    assert {a["id"] for a in first}.isdisjoint({a["id"] for a in second})


async def test_list_rejects_an_oversized_limit(lead_client: AsyncClient) -> None:
    """DoS guard. Without le=100, ?limit=10000000 asks the database to
    materialise the whole table into memory."""
    assert (await lead_client.get(f"{SERVICES}?limit=100000")).status_code == 422


async def test_list_sorts_by_importance_and_not_by_alphabet(
    lead_client: AsyncClient,
) -> None:
    """REGRESSION TEST. The column is text, and the alphabetical order is
    critical, high, low, medium: close enough to right that nobody noticed."""
    for level in ("high", "low", "critical", "medium"):
        await lead_client.post(
            SERVICES, json=payload(slug=f"api-{level}", criticality=level)
        )

    async def order(direction: str) -> list[str]:
        url = f"{SERVICES}?sort_by=criticality&sort_order={direction}"
        items = (await lead_client.get(url)).json()["items"]
        return [item["criticality"] for item in items]

    assert await order("desc") == ["critical", "high", "medium", "low"]
    assert await order("asc") == ["low", "medium", "high", "critical"]


async def test_list_filters_by_type(lead_client: AsyncClient) -> None:
    await lead_client.post(SERVICES, json=payload(slug="api-1"))
    await lead_client.post(
        SERVICES, json=payload(slug="orders-db", service_type="database")
    )

    body = (await lead_client.get(f"{SERVICES}?service_type=database")).json()

    assert body["total"] == 1
    assert body["items"][0]["slug"] == "orders-db"


async def test_list_search_matches_slug_or_name_case_insensitively(
    lead_client: AsyncClient,
) -> None:
    await lead_client.post(SERVICES, json=payload(slug="api-1", name="Checkout"))
    await lead_client.post(
        SERVICES, json=payload(slug="orders-db", name="Main Postgres")
    )

    body = (await lead_client.get(f"{SERVICES}?search=POSTGRES")).json()

    assert body["total"] == 1
    assert body["items"][0]["slug"] == "orders-db"


# --- Update -----------------------------------------------------------------


async def test_patch_updates_only_the_supplied_fields(
    lead_client: AsyncClient,
) -> None:
    created = (
        await lead_client.post(SERVICES, json=payload(notes="Owned by Asha"))
    ).json()

    response = await lead_client.patch(
        f"{SERVICES}/{created['id']}", json={"team": "Platform"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["team"] == "Platform"
    assert body["notes"] == "Owned by Asha"   # NOT wiped
    assert body["name"] == "Checkout API"     # NOT wiped


async def test_patch_rejects_unknown_fields(lead_client: AsyncClient) -> None:
    """extra="forbid" on ServiceUpdate.

    Silently ignoring an unknown field is worse than rejecting it: a client
    with a typo believes the update worked and finds out much later that it
    did not.
    """
    created = (await lead_client.post(SERVICES, json=payload())).json()

    response = await lead_client.patch(
        f"{SERVICES}/{created['id']}", json={"nmae": "typo"}
    )

    assert response.status_code == 422


async def test_patch_cannot_change_the_slug(lead_client: AsyncClient) -> None:
    """`slug` is what alerts and scripts call it, so it never changes."""
    created = (await lead_client.post(SERVICES, json=payload())).json()

    response = await lead_client.patch(
        f"{SERVICES}/{created['id']}", json={"slug": "renamed"}
    )

    assert response.status_code == 422


async def test_patch_returns_404_for_a_missing_service(
    lead_client: AsyncClient,
) -> None:
    response = await lead_client.patch(f"{SERVICES}/999999", json={"name": "X"})

    assert response.status_code == 404


# --- Delete -----------------------------------------------------------------


async def test_delete_returns_204_with_no_body(lead_client: AsyncClient) -> None:
    created = (await lead_client.post(SERVICES, json=payload())).json()

    response = await lead_client.delete(f"{SERVICES}/{created['id']}")

    assert response.status_code == 204
    assert response.content == b""


async def test_delete_actually_removes_the_service(
    lead_client: AsyncClient,
) -> None:
    created = (await lead_client.post(SERVICES, json=payload())).json()
    await lead_client.delete(f"{SERVICES}/{created['id']}")

    assert (await lead_client.get(f"{SERVICES}/{created['id']}")).status_code == 404


async def test_delete_returns_404_for_a_missing_service(
    lead_client: AsyncClient,
) -> None:
    assert (await lead_client.delete(f"{SERVICES}/999999")).status_code == 404


# --- Soft delete ------------------------------------------------------------


async def test_deleted_service_disappears_from_the_list(
    lead_client: AsyncClient,
) -> None:
    created = (await lead_client.post(SERVICES, json=payload())).json()
    await lead_client.delete(f"{SERVICES}/{created['id']}")

    assert (await lead_client.get(SERVICES)).json()["total"] == 0


async def test_tag_can_be_reused_after_deletion(lead_client: AsyncClient) -> None:
    """THE TEST THAT JUSTIFIES THE PARTIAL UNIQUE INDEX.

    With a plain UNIQUE(slug), the soft-deleted row would still occupy the slug
    and this second POST would 409 against a row the user cannot see and
    believes they deleted. It looks like a database bug and is impossible to
    explain to anyone.

    The partial index — UNIQUE (slug) WHERE deleted_at IS NULL — excludes dead
    rows, so the slug is genuinely free again.
    """
    first = (await lead_client.post(SERVICES, json=payload(slug="checkout-api"))).json()
    await lead_client.delete(f"{SERVICES}/{first['id']}")

    response = await lead_client.post(SERVICES, json=payload(slug="checkout-api"))

    assert response.status_code == 201
    assert response.json()["id"] != first["id"]


async def test_restore_brings_the_service_back(lead_client: AsyncClient) -> None:
    created = (await lead_client.post(SERVICES, json=payload())).json()
    await lead_client.delete(f"{SERVICES}/{created['id']}")

    response = await lead_client.post(f"{SERVICES}/{created['id']}/restore")

    assert response.status_code == 200
    assert (await lead_client.get(f"{SERVICES}/{created['id']}")).status_code == 200


async def test_restore_conflicts_when_the_slug_was_reused(
    lead_client: AsyncClient,
) -> None:
    """Deleting frees the slug; someone takes it; restoring must now 409.

    Without this check the database would raise a duplicate-key error the
    client cannot interpret.
    """
    first = (await lead_client.post(SERVICES, json=payload(slug="checkout-api"))).json()
    await lead_client.delete(f"{SERVICES}/{first['id']}")
    await lead_client.post(SERVICES, json=payload(slug="checkout-api"))

    response = await lead_client.post(f"{SERVICES}/{first['id']}/restore")

    assert response.status_code == 409
    assert response.json()["error"]["details"]["field"] == "slug"


async def test_restoring_a_live_service_is_a_no_op(
    lead_client: AsyncClient,
) -> None:
    """Idempotent, so a client can retry a request that timed out."""
    created = (await lead_client.post(SERVICES, json=payload())).json()

    response = await lead_client.post(f"{SERVICES}/{created['id']}/restore")

    assert response.status_code == 200
    assert response.json()["id"] == created["id"]


async def test_deleted_at_is_never_exposed(
    lead_client: AsyncClient,
) -> None:
    """ServiceRead does not declare deleted_at, so it cannot leak.

    Soft-delete bookkeeping is an implementation detail. Exposing it would
    tell clients about rows they are not entitled to know exist.
    """
    body = (await lead_client.post(SERVICES, json=payload())).json()

    assert "deleted_at" not in body


# --- Status transitions -----------------------------------------------------


async def test_status_can_move_to_down(
    lead_client: AsyncClient,
) -> None:
    created = (await lead_client.post(SERVICES, json=payload())).json()

    response = await lead_client.patch(
        f"{SERVICES}/{created['id']}/status",
        json={"status": "down", "reason": "planned migration"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "down"


async def test_retired_is_terminal(lead_client: AsyncClient) -> None:
    """422, not 400 and not 409.

    The payload is syntactically perfect and every field is individually
    valid. The operation is forbidden by a DOMAIN RULE that no database
    constraint could express — which is exactly what BusinessRuleError and
    422 are for.
    """
    created = (await lead_client.post(SERVICES, json=payload())).json()
    await lead_client.patch(
        f"{SERVICES}/{created['id']}/status", json={"status": "retired"}
    )

    response = await lead_client.patch(
        f"{SERVICES}/{created['id']}/status", json={"status": "healthy"}
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "business_rule_violation"


async def test_generic_patch_still_cannot_change_status(
    lead_client: AsyncClient,
) -> None:
    """The state machine must not be bypassable through the generic update.

    `status` is absent from ServiceUpdate, and extra="forbid" rejects it. If
    someone ever adds it back, this test fails — which is the point.
    """
    created = (await lead_client.post(SERVICES, json=payload())).json()

    response = await lead_client.patch(
        f"{SERVICES}/{created['id']}", json={"status": "retired"}
    )

    assert response.status_code == 422


# --- Sorting ----------------------------------------------------------------


async def test_sort_by_slug_ascending(lead_client: AsyncClient) -> None:
    for slug in ("api-3", "api-1", "api-2"):
        await lead_client.post(SERVICES, json=payload(slug=slug))

    body = (await lead_client.get(f"{SERVICES}?sort_by=slug&sort_order=asc")).json()

    assert [a["slug"] for a in body["items"]] == [
        "api-1",
        "api-2",
        "api-3",
    ]


async def test_sort_by_slug_descending(lead_client: AsyncClient) -> None:
    for slug in ("api-1", "api-3", "api-2"):
        await lead_client.post(SERVICES, json=payload(slug=slug))

    body = (await lead_client.get(f"{SERVICES}?sort_by=slug&sort_order=desc")).json()

    assert [a["slug"] for a in body["items"]] == [
        "api-3",
        "api-2",
        "api-1",
    ]


async def test_unknown_sort_field_is_rejected(lead_client: AsyncClient) -> None:
    """Allowlist enforcement, before any query is built."""
    response = await lead_client.get(f"{SERVICES}?sort_by=notes")

    assert response.status_code == 422


async def test_sort_field_cannot_be_used_for_injection(
    lead_client: AsyncClient,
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
        "slug; DROP TABLE services --",
        "slug UNION SELECT 1",
        "(SELECT 1)",
        "slug--",
    ):
        response = await lead_client.get(f"{SERVICES}?sort_by={attack}")
        assert response.status_code == 422, f"not rejected: {attack!r}"

    # And the table is still there.
    assert (await lead_client.get(SERVICES)).status_code == 200


async def test_sorting_by_a_non_unique_column_still_paginates_stably(
    lead_client: AsyncClient,
) -> None:
    """Guards the id tiebreaker in _apply_sort.

    Every service here has the same status, so sorting by status leaves them
    all tied. SQL promises nothing about the order of tied rows, and Postgres
    genuinely returns them differently between calls — so without the
    tiebreaker, page 2 could repeat rows from page 1.
    """
    for i in range(6):
        await lead_client.post(SERVICES, json=payload(slug=f"api-{i}"))

    query = f"{SERVICES}?sort_by=status&sort_order=asc"
    first = (await lead_client.get(f"{query}&limit=3&offset=0")).json()["items"]
    second = (await lead_client.get(f"{query}&limit=3&offset=3")).json()["items"]

    assert {a["id"] for a in first}.isdisjoint({a["id"] for a in second})


# --- Authorization ----------------------------------------------------------


async def test_unauthenticated_requests_are_rejected(
    api_client: AsyncClient,
) -> None:
    """Every service endpoint requires a token. 401, not 403.

    401 means "who are you?"; 403 means "I know who you are, and no".
    Retrying after logging in fixes a 401 and never fixes a 403.
    """
    assert (await api_client.get(SERVICES)).status_code == 401
    assert (await api_client.post(SERVICES, json=payload())).status_code == 401
    assert (await api_client.get(f"{SERVICES}/1")).status_code == 401
    assert (await api_client.delete(f"{SERVICES}/1")).status_code == 401


async def test_engineer_can_read_services(
    engineer_client: AsyncClient,
) -> None:
    """Everyone on call looks services up. Reading is the job."""
    assert (await engineer_client.get(SERVICES)).status_code == 200


async def test_engineer_cannot_create_services(
    engineer_client: AsyncClient,
) -> None:
    """403. Authenticated, correct payload, insufficient role."""
    response = await engineer_client.post(SERVICES, json=payload())

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "permission_denied"


async def test_engineer_cannot_modify_or_delete_services(
    engineer_client: AsyncClient,
    lead_client: AsyncClient,
) -> None:
    """Every write path, not just the obvious one.

    Checking only POST would leave PATCH, the status transition, restore and
    DELETE unguarded — and a partially-enforced permission is worse than an
    absent one, because it reads as if it were covered.

    Note both fixtures share the underlying client object, so the lead
    header is applied last; the service is created first, then the engineer
    header replaces it.
    """
    created = (await lead_client.post(SERVICES, json=payload())).json()
    service_id = created["id"]

    # Re-apply the engineer's credentials after the lead's setup.
    from tests.conftest import auth_header, login

    tokens = await login(engineer_client, "engineer@example.com")
    engineer_client.headers.update(auth_header(tokens["access_token"]))

    assert (
        await engineer_client.patch(
            f"{SERVICES}/{service_id}", json={"team": "Elsewhere"}
        )
    ).status_code == 403
    assert (
        await engineer_client.patch(
            f"{SERVICES}/{service_id}/status", json={"status": "retired"}
        )
    ).status_code == 403
    assert (
        await engineer_client.post(f"{SERVICES}/{service_id}/restore")
    ).status_code == 403
    assert (
        await engineer_client.delete(f"{SERVICES}/{service_id}")
    ).status_code == 403


async def test_admin_can_write_services(admin_client: AsyncClient) -> None:
    """Admins are listed explicitly on the write endpoints.

    Roles are never compared by ordering — `if role >= LEAD` would
    break silently the moment a role is inserted into the middle of the enum.
    This test is what proves ADMIN was actually included in the list.
    """
    assert (await admin_client.post(SERVICES, json=payload())).status_code == 201


# --- Isolation --------------------------------------------------------------


async def test_each_test_starts_with_an_empty_table(
    lead_client: AsyncClient,
) -> None:
    """Proves the transactional rollback fixture works.

    Every test above created services. If any of that data survived, this
    would fail. A suite whose tests can see each other's writes produces
    failures that depend on execution order — the worst kind to debug.
    """
    assert (await lead_client.get(SERVICES)).json()["total"] == 0
