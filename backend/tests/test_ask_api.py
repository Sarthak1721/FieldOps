"""POST /ask over HTTP: what a client may, and may not, influence.

test_rag.py covers how an answer is built. This file covers the edge around
it — which knobs belong to the client, how often one person may ask, and what
the server holds on to while it waits for the model.
"""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.api import deps
from app.core.config import get_settings
from app.core.rate_limit import SlidingWindowRateLimiter
from app.db.session import SESSION_OPTIONS
from app.models.user import UserRole
from app.repositories.guide import GuideRepository, SearchHit
from app.repositories.service import ServiceRepository
from app.services.guide import GuideService
from app.services.llm import LLMResponse
from app.services.rag import RAGService
from tests.conftest import auth_header, create_user_directly, login
from tests.test_rag import FakeGuideService, FakeLLM, make_hit

pytestmark = pytest.mark.integration

QUESTION = {"question": "Why does checkout return 502?"}


class ConstantEmbeddings:
    """Every text gets the same vector. These tests are not about search."""

    async def aembed_query(self, text: str) -> list[float]:
        return [1.0] + [0.0] * 383


class OneHitRepository(GuideRepository):
    """Runs the real query, then pretends it found something.

    The query matters: without one, no connection would ever be taken and a
    test about giving it back would pass for the wrong reason.
    """

    async def search_by_meaning(
        self, *args: object, **kwargs: object
    ) -> list[SearchHit]:
        await super().search_by_meaning(*args, **kwargs)
        return [make_hit()]


def overrides(client: AsyncClient) -> dict:
    return client._transport.app.dependency_overrides


@pytest.fixture
def rag(engineer_client: AsyncClient) -> tuple[FakeGuideService, FakeLLM]:
    """The real endpoint with search and the model replaced."""
    guides, llm = FakeGuideService(), FakeLLM()
    overrides(engineer_client)[deps.get_rag_service] = lambda: RAGService(
        guides, llm, get_settings()
    )
    return guides, llm


def allow(client: AsyncClient, *, per_minute: int, per_day: int) -> None:
    """Swap in small limits. One pair for the whole test, as in production."""
    limiters = deps.QuestionLimiters(
        minute=SlidingWindowRateLimiter(max_requests=per_minute, window_seconds=60),
        day=SlidingWindowRateLimiter(max_requests=per_day, window_seconds=86400),
    )
    overrides(client)[deps.get_question_limiters] = lambda: limiters


# --- The question -----------------------------------------------------------


async def test_the_title_of_an_incident_is_always_long_enough(
    engineer_client: AsyncClient, rag: tuple[FakeGuideService, FakeLLM]
) -> None:
    """An incident can be called "OOM", and the app asks about it with exactly
    that."""
    response = await engineer_client.post("/api/v1/ask", json={"question": "OOM"})

    assert response.status_code == 200


# --- The similarity floor ---------------------------------------------------


async def test_a_client_cannot_switch_off_the_refusal_rule(
    engineer_client: AsyncClient, rag: tuple[FakeGuideService, FakeLLM]
) -> None:
    """REGRESSION TEST. `min_similarity` used to be a field on this request.

    Sending 0 let every passage through, so the model was called with pages
    that had nothing to do with the question — the one thing the README
    promises never happens, and any signed-in user could do it.
    """
    _guides, llm = rag

    response = await engineer_client.post(
        "/api/v1/ask", json={**QUESTION, "min_similarity": 0}
    )

    assert response.status_code == 422
    assert llm.calls == []


async def test_the_floor_comes_from_the_server_settings(
    engineer_client: AsyncClient, rag: tuple[FakeGuideService, FakeLLM]
) -> None:
    guides, _llm = rag

    await engineer_client.post("/api/v1/ask", json=QUESTION)

    assert guides.searches[0]["min_similarity"] == 0.6


# --- How often one person may ask -------------------------------------------


async def test_one_person_cannot_ask_without_limit(
    engineer_client: AsyncClient,
    db_session: AsyncSession,
    rag: tuple[FakeGuideService, FakeLLM],
) -> None:
    """Every question is a paid LLM call. Before this, sixty in a row from one
    account all went through, and nothing would have stopped six thousand."""
    _guides, llm = rag
    allow(engineer_client, per_minute=2, per_day=100)

    codes = [
        (await engineer_client.post("/api/v1/ask", json=QUESTION)).status_code
        for _ in range(3)
    ]

    assert codes == [200, 200, 429]
    assert len(llm.calls) == 2, "the refused question still reached the model"

    # Limited per PERSON: a colleague on the same office network is unaffected.
    await create_user_directly(
        db_session, email="colleague@example.com", role=UserRole.ENGINEER
    )
    tokens = await login(engineer_client, "colleague@example.com")
    response = await engineer_client.post(
        "/api/v1/ask", json=QUESTION, headers=auth_header(tokens["access_token"])
    )
    assert response.status_code == 200


async def test_the_limit_says_how_long_to_wait(
    engineer_client: AsyncClient, rag: tuple[FakeGuideService, FakeLLM]
) -> None:
    """A minute and a day need different advice. "Wait a moment" is wrong for
    someone who has used up today's questions."""
    allow(engineer_client, per_minute=1, per_day=100)
    await engineer_client.post("/api/v1/ask", json=QUESTION)
    minute = await engineer_client.post("/api/v1/ask", json=QUESTION)

    allow(engineer_client, per_minute=100, per_day=1)
    await engineer_client.post("/api/v1/ask", json=QUESTION)
    day = await engineer_client.post("/api/v1/ask", json=QUESTION)

    assert minute.status_code == day.status_code == 429
    assert 0 < int(minute.headers["Retry-After"]) <= 60
    assert int(day.headers["Retry-After"]) > 3600
    assert "today" in day.json()["error"]["message"]


async def test_the_default_limit_is_switched_on(
    engineer_client: AsyncClient, rag: tuple[FakeGuideService, FakeLLM]
) -> None:
    """The tests above bring their own limits. This one proves the endpoint is
    wired to the real ones."""
    allowed = get_settings().ASK_LIMIT_PER_MINUTE

    codes = [
        (await engineer_client.post("/api/v1/ask", json=QUESTION)).status_code
        for _ in range(allowed + 1)
    ]

    assert codes == [200] * allowed + [429]


# --- What is held while the model thinks ------------------------------------


async def test_no_database_connection_is_held_while_the_model_replies(
    test_database: None,
) -> None:
    """REGRESSION TEST for the bug that froze everyone else.

    Each question kept its connection for as long as the model took. The pool
    holds 15, so fifteen people waiting on an 8-second answer left none for
    anything else, and the service list went from 15 ms to 6.7 s.
    """
    engine = create_async_engine(get_settings().sqlalchemy_database_uri)
    in_use: dict[str, int] = {}

    class WatchingRepository(OneHitRepository):
        async def whole_guides(
            self, *args: object, **kwargs: object
        ) -> list[SearchHit]:
            """The last thing that is read from the database."""
            pieces = await super().whole_guides(*args, **kwargs)
            in_use["after the search"] = engine.pool.checkedout()
            return pieces

    class WatchingLLM(FakeLLM):
        async def complete(self, **kwargs: object) -> LLMResponse:
            in_use["while the model replies"] = engine.pool.checkedout()
            return await super().complete(**kwargs)

    try:
        async with AsyncSession(engine, **SESSION_OPTIONS) as session:
            guides = GuideService(
                WatchingRepository(session),
                ServiceRepository(session),
                ConstantEmbeddings(),
                session,
                get_settings(),
            )
            await RAGService(guides, WatchingLLM(), get_settings()).ask("Why?")
    finally:
        await engine.dispose()

    assert in_use == {"after the search": 1, "while the model replies": 0}


async def test_the_answer_survives_giving_the_connection_back(
    engineer_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The obvious way to release a connection is rollback(), and it breaks
    the endpoint: it expires the signed-in user, whose id the route logs after
    the answer, and the request dies with a 500 once the model has been paid.

    Everything here is real except the search result, the vector and the model.
    """
    monkeypatch.setattr(deps, "get_embedding_model", ConstantEmbeddings)
    app_overrides = overrides(engineer_client)
    app_overrides[deps.get_guide_repository] = lambda: OneHitRepository(db_session)
    app_overrides[deps.get_llm_client] = FakeLLM

    response = await engineer_client.post("/api/v1/ask", json=QUESTION)

    assert response.status_code == 200
    assert response.json()["grounded"] is True
