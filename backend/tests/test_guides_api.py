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
