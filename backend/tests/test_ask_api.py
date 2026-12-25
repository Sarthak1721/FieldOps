"""POST /ask over HTTP: what a client may, and may not, influence.

test_rag.py covers how an answer is built. This file covers the edge around
it — which knobs belong to the client, and what the server holds on to while
it waits for the model.
"""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.api import deps
from app.core.config import get_settings
from app.repositories.asset import AssetRepository
from app.repositories.manual import ManualRepository, SearchHit
from app.services.llm import LLMResponse
from app.services.manual import ManualService
from app.services.rag import RAGService
from tests.test_rag import FakeLLM, FakeManualService, make_hit

pytestmark = pytest.mark.integration

QUESTION = {"question": "Why is the bearing running hot?"}


class ConstantEmbeddings:
    """Every text gets the same vector. These tests are not about search."""

    async def aembed_query(self, text: str) -> list[float]:
        return [1.0] + [0.0] * 383


class OneHitRepository(ManualRepository):
    """Runs the real query, then pretends it found something.

    The query matters: without one, no connection would ever be taken and a
    test about giving it back would pass for the wrong reason.
    """

    async def search(self, *args: object, **kwargs: object) -> list[SearchHit]:
        await super().search(*args, **kwargs)
        return [make_hit()]


def overrides(client: AsyncClient) -> dict:
    return client._transport.app.dependency_overrides


@pytest.fixture
def rag(technician_client: AsyncClient) -> tuple[FakeManualService, FakeLLM]:
    """The real endpoint with search and the model replaced."""
    manuals, llm = FakeManualService(), FakeLLM()
    overrides(technician_client)[deps.get_rag_service] = lambda: RAGService(
        manuals, llm, get_settings()
    )
    return manuals, llm


# --- The similarity floor ---------------------------------------------------


async def test_a_client_cannot_switch_off_the_refusal_rule(
    technician_client: AsyncClient, rag: tuple[FakeManualService, FakeLLM]
) -> None:
    """REGRESSION TEST. `min_similarity` used to be a field on this request.

    Sending 0 let every passage through, so the model was called with pages
    that had nothing to do with the question — the one thing the README
    promises never happens, and any signed-in user could do it.
    """
    _manuals, llm = rag

    response = await technician_client.post(
        "/api/v1/ask", json={**QUESTION, "min_similarity": 0}
    )

    assert response.status_code == 422
    assert llm.calls == []


async def test_the_floor_comes_from_the_server_settings(
    technician_client: AsyncClient, rag: tuple[FakeManualService, FakeLLM]
) -> None:
    manuals, _llm = rag

    await technician_client.post("/api/v1/ask", json=QUESTION)

    assert manuals.search_calls[0]["min_similarity"] == 0.6


# --- What is held while the model thinks ------------------------------------


async def test_no_database_connection_is_held_while_the_model_replies(
    test_database: None,
) -> None:
    """REGRESSION TEST for the bug that froze everyone else.

    Each question kept its connection for as long as the model took. The pool
    holds 15, so fifteen people waiting on an 8-second answer left none for
    anything else, and the asset list went from 15 ms to 6.7 s.
    """
    engine = create_async_engine(get_settings().sqlalchemy_database_uri)
    in_use: dict[str, int] = {}

    class WatchingRepository(OneHitRepository):
        async def search(self, *args: object, **kwargs: object) -> list[SearchHit]:
            hits = await super().search(*args, **kwargs)
            in_use["after the search"] = engine.pool.checkedout()
            return hits

    class WatchingLLM(FakeLLM):
        async def complete(self, **kwargs: object) -> LLMResponse:
            in_use["while the model replies"] = engine.pool.checkedout()
            return await super().complete(**kwargs)

    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            manuals = ManualService(
                WatchingRepository(session),
                AssetRepository(session),
                ConstantEmbeddings(),
                session,
                get_settings(),
            )
            await RAGService(manuals, WatchingLLM(), get_settings()).ask("Why?")
    finally:
        await engine.dispose()

    assert in_use == {"after the search": 1, "while the model replies": 0}


async def test_the_answer_survives_giving_the_connection_back(
    technician_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The obvious way to release a connection is rollback(), and it breaks
    the endpoint: it expires the signed-in user, whose id the route logs after
    the answer, and the request dies with a 500 once the model has been paid.

    Everything here is real except the search result, the vector and the model.
    """
    monkeypatch.setattr(deps, "get_embedding_model", ConstantEmbeddings)
    app_overrides = overrides(technician_client)
    app_overrides[deps.get_manual_repository] = lambda: OneHitRepository(db_session)
    app_overrides[deps.get_llm_client] = FakeLLM

    response = await technician_client.post("/api/v1/ask", json=QUESTION)

    assert response.status_code == 200
    assert response.json()["grounded"] is True
