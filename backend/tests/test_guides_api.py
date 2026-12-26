"""One guide, all the way: uploaded, indexed, found, cited.

The other files test one part each. This one is here for the seams between
them, because a section that is stored and never reaches the screen has passed
every one of those tests.

Only the two models are replaced.
"""

from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import worker
from app.api import deps
from app.core.config import get_settings
from app.db.session import SESSION_OPTIONS
from app.models.service import Service, ServiceCriticality, ServiceType
from tests.test_guide_upload import PDF
from tests.test_rag import FakeLLM

pytestmark = pytest.mark.integration

GUIDE = b"""\
# Checkout returns 502

## Meaning
The load balancer has no healthy server.

## Mitigation
Roll back:

```shell
kubectl -n payments rollout undo deploy/checkout-api
```
"""


class SameForEverything:
    """An embedding model that finds everything equally similar."""

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * 383 for _ in texts]

    async def aembed_query(self, text: str) -> list[float]:
        return [1.0] + [0.0] * 383


@pytest.fixture
async def checkout(
    lead_client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Service:
    """A service whose only guide went in through the API and the worker."""
    settings = get_settings().model_copy(update={"UPLOAD_DIR": str(tmp_path)})
    lead_client._transport.app.dependency_overrides[get_settings] = lambda: settings
    sessions = async_sessionmaker(
        bind=db_session.bind,
        join_transaction_mode="create_savepoint",
        **SESSION_OPTIONS,
    )
    monkeypatch.setattr(deps, "get_embedding_model", SameForEverything)
    monkeypatch.setattr(worker, "get_embedding_model", SameForEverything)
    monkeypatch.setattr(worker, "get_sessionmaker", lambda: sessions)
    monkeypatch.setattr(worker, "get_settings", lambda: settings)

    service = Service(
        slug="checkout-api",
        name="Checkout API",
        service_type=ServiceType.API,
        criticality=ServiceCriticality.CRITICAL,
        team="Payments",
    )
    db_session.add(service)
    await db_session.commit()

    response = await lead_client.post(
        f"/api/v1/services/{service.id}/guides",
        files={"file": ("CheckoutReturns502.md", GUIDE, "text/markdown")},
    )
    assert response.status_code == 202, response.text
    assert await worker.process_next() is True
    return service


async def test_a_markdown_guide_becomes_searchable(
    checkout: Service, lead_client: AsyncClient
) -> None:
    (guide,) = (
        await lead_client.get(f"/api/v1/services/{checkout.id}/guides")
    ).json()
    assert guide["status"] == "ready"
    assert guide["title"] == "CheckoutReturns502"
    assert guide["page_count"] is None

    response = await lead_client.post(
        "/api/v1/guides/search", json={"query": "how do I roll back?"}
    )

    best = response.json()["results"][0]
    assert best["guide_title"] == "CheckoutReturns502"
    assert best["section"] == "Mitigation"
    assert best["page_number"] is None
    assert "rollout undo" in best["content"]


async def test_an_answer_cites_the_section_it_came_from(
    checkout: Service, lead_client: AsyncClient
) -> None:
    llm = FakeLLM("Roll back [2].")
    lead_client._transport.app.dependency_overrides[deps.get_llm_client] = lambda: llm

    response = await lead_client.post(
        "/api/v1/ask", json={"question": "Checkout is down, what now?"}
    )

    body = response.json()
    assert body["grounded"] is True
    assert body["retrieved_count"] == 2
    (citation,) = body["citations"]
    assert citation["number"] == 2
    assert citation["guide_title"] == "CheckoutReturns502"
    assert citation["section"] == "Mitigation"
    # COMPLETE. Whoever checks an answer needs the command, and that is usually
    # the last thing in a section.
    assert citation["excerpt"].endswith("deploy/checkout-api\n```")

    prompt = llm.calls[0]["user"]
    assert 'source="CheckoutReturns502, section Meaning"' in prompt
    assert 'source="CheckoutReturns502, section Mitigation"' in prompt


async def test_zero_bytes_in_pasted_output_do_not_matter(
    checkout: Service, lead_client: AsyncClient
) -> None:
    """Postgres cannot take them, and the question goes through Postgres."""
    response = await lead_client.post(
        "/api/v1/guides/search", json={"query": "error\u0000\u0000 502"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["total"] == 2


# --- Reading a whole guide --------------------------------------------------


async def upload(
    client: AsyncClient, service: Service, name: str, content: bytes
) -> str:
    """Upload a guide without indexing it. Returns where to read it."""
    response = await client.post(
        f"/api/v1/services/{service.id}/guides", files={"file": (name, content)}
    )
    assert response.status_code == 202, response.text
    return f"/api/v1/guides/{response.json()['id']}"


async def test_a_guide_can_be_read_from_beginning_to_end(
    checkout: Service, lead_client: AsyncClient
) -> None:
    found = (
        await lead_client.post(
            "/api/v1/guides/search", json={"query": "how do I roll back?"}
        )
    ).json()["results"]

    response = await lead_client.get(f"/api/v1/guides/{found[0]['guide_id']}/text")

    assert response.json() == [
        {"name": "Meaning", "text": "The load balancer has no healthy server."},
        {
            "name": "Mitigation",
            "text": "Roll back:\n\n```shell\n"
            "kubectl -n payments rollout undo deploy/checkout-api\n```",
        },
    ]
    # A result can point at its place in the guide, because the names agree.
    assert {hit["section"] for hit in found} == {"Meaning", "Mitigation"}


async def test_reading_does_not_wait_for_indexing(
    checkout: Service, lead_client: AsyncClient
) -> None:
    """And it is not cut anywhere, however long a section is."""
    script = "\n".join(f"echo {number}" for number in range(3000))
    content = f"Read this first.\n\n# Steps\n```\n{script}\n```\n"
    guide = await upload(lead_client, checkout, "long.md", content.encode())

    assert (await lead_client.get(guide)).json()["status"] == "pending"
    assert (await lead_client.get(f"{guide}/text")).json() == [
        {"name": None, "text": "Read this first."},
        {"name": "Steps", "text": f"```\n{script}\n```"},
    ]


async def test_a_pdf_is_read_as_the_file_it_is(
    checkout: Service, lead_client: AsyncClient
) -> None:
    # The content decides, as it does everywhere else.
    guide = await upload(lead_client, checkout, "Checkout \u2013 old.md", PDF)
    assert (await lead_client.get(guide)).json()["is_pdf"] is True

    text = await lead_client.get(f"{guide}/text")
    file = await lead_client.get(f"{guide}/file")

    assert text.status_code == 422
    assert "is a PDF" in text.json()["error"]["message"]
    assert file.content == PDF
    assert file.headers["content-type"] == "application/pdf"


async def test_a_file_cannot_pretend_to_be_a_web_page(
    checkout: Service, lead_client: AsyncClient
) -> None:
    page = b"<html><script>alert(document.domain)</script></html>"
    guide = await upload(lead_client, checkout, "guide.md", page)

    file = await lead_client.get(f"{guide}/file")

    assert file.content == page
    assert file.headers["content-type"].startswith("text/plain")
    assert file.headers["x-content-type-options"] == "nosniff"
    assert file.headers["content-disposition"] == 'attachment; filename="guide.md"'


@pytest.mark.parametrize("what", ["text", "file"])
async def test_a_guide_that_is_not_there_says_so(
    checkout: Service, lead_client: AsyncClient, tmp_path: Path, what: str
) -> None:
    guide = await upload(lead_client, checkout, "guide.md", b"# Soon gone\nText.")
    for stored in tmp_path.iterdir():
        stored.unlink()

    lost = await lead_client.get(f"{guide}/{what}")
    unknown = await lead_client.get(f"/api/v1/guides/999999/{what}")
    lead_client.headers.pop("Authorization")
    stranger = await lead_client.get(f"{guide}/{what}")

    assert lost.status_code == 422
    assert "missing" in lost.json()["error"]["message"]
    assert unknown.status_code == 404
    assert stranger.status_code == 401
