"""How often does the search find the right guide?

    python -m evaluation.run             prints three tables
    python -m evaluation.run --details   and what was found for every question

Loads the 108 guides that the questions were written for, asks every question
and counts. That takes a database and the real embedding model, so it is not
one of the tests. CI runs it on every pull request, and it fails there if the
search has become worse than MINIMUM.

EVERYTHING IS UNDONE AT THE END. The guides go into the database from your
settings, but in one transaction that is rolled back. Nobody else sees them.
"""

import argparse
import asyncio
import re
import sys
import tempfile
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import Settings, get_settings
from app.models.guide import Guide, GuideChunk, GuideStatus
from app.models.service import Service, ServiceCriticality, ServiceType
from app.models.user import User, UserRole
from app.repositories.guide import GuideRepository, SearchHit
from app.repositories.service import ServiceRepository
from app.services.chunking import split_text
from app.services.embedding import EmbeddingModel
from app.services.guide import CANDIDATES, GuideService
from app.services.search_text import both_spellings, spell_out
from evaluation.questions import ANSWERED, NOT_COVERED

SAMPLE_GUIDES = Path(__file__).parent.parent / "sample_guides"

#: Two guides were written for this project and not by anybody else. They are
#: left out, also because one of the questions that nothing should answer is
#: about exactly what one of them explains.
OWN_FOLDERS = {"checkout-api", "orders-db"}

#: The search has to find a right guide for this share of the questions, among
#: as many guides as an answer is built from. It was 84% when this was set, and
#: a pull request should not fail over one question more or less.
MINIMUM = 0.80

FLOORS = (0.50, 0.55, 0.60, 0.65, 0.70, 0.75)

Search = Callable[[str], Awaitable[list[SearchHit]]]


# --- Counting ---------------------------------------------------------------


@dataclass(frozen=True)
class Result:
    """What one way of searching found, for every question."""

    name: str
    hits: dict[str, list[SearchHit]]

    def place(
        self, question: str, right: Sequence[str], floor: float = 0.0
    ) -> int | None:
        """Where the first right guide is, counted in guides. 1 is the top."""
        titles = dict.fromkeys(
            hit.guide_title for hit in self.hits[question] if hit.similarity >= floor
        )
        for place, title in enumerate(titles, start=1):
            if title in right:
                return place
        return None

    def found(
        self, answers: Mapping[str, Sequence[str]], within: int, floor: float = 0.0
    ) -> float:
        """The share of these questions that find a right guide."""
        places = [
            self.place(question, right, floor) for question, right in answers.items()
        ]
        return sum(p is not None and p <= within for p in places) / len(places)

    def refused(self, questions: Sequence[str], floor: float) -> float:
        """The share of these questions that find nothing at all."""
        empty = [
            all(hit.similarity < floor for hit in self.hits[question])
            for question in questions
        ]
        return sum(empty) / len(empty)


async def ask_everything(name: str, search: Search) -> Result:
    questions = [*ANSWERED, *NOT_COVERED, *alert_names()]
    return Result(name, {question: await search(question) for question in questions})


def alert_names() -> dict[str, list[str]]:
    """What somebody types who copies the name out of an alert."""
    return {path.stem: [path.stem] for path in guide_files()}


# --- The guides, twice ------------------------------------------------------
#
# Each version belongs to a service of its own, because a search can be limited
# to one service. That keeps them apart, and away from whatever else is there.


def guide_files() -> list[Path]:
    return [
        path
        for path in sorted(SAMPLE_GUIDES.glob("*/*.md"))
        if path.parent.name not in OWN_FOLDERS
    ]


async def add_service(session: AsyncSession, slug: str) -> tuple[Service, User]:
    user = User(
        email=f"{slug}@example.com",
        full_name="Evaluation",
        password_hash="not a hash, so nobody can log in",
        role=UserRole.LEAD,
    )
    service = Service(
        slug=slug,
        name=slug,
        service_type=ServiceType.SERVER,
        criticality=ServiceCriticality.LOW,
        team="Evaluation",
    )
    session.add_all([user, service])
    await session.flush()
    return service, user


async def index_like_the_app(session: AsyncSession, guides: GuideService) -> int:
    """Through the real upload and the real worker code. Returns the service."""
    service, user = await add_service(session, "evaluation-now")
    for path in guide_files():
        guide = await guides.upload(
            service.id,
            filename=path.name,
            content=path.read_bytes(),
            title=None,
            uploaded_by=user,
        )
        await guides.process(guide.id)
    return service.id


async def index_like_before(session: AsyncSession, model: EmbeddingModel) -> int:
    """The first version of this app: cut every 1,000 characters, wherever that
    is, and without the name of the guide."""
    service, user = await add_service(session, "evaluation-before")
    for path in guide_files():
        body = path.read_text(encoding="utf-8")
        body = re.sub(r"\A---\n.*?\n---\n", "", body, flags=re.DOTALL)
        chunks = split_text(body, chunk_size=1000, overlap=150)
        vectors = await model.aembed_documents([chunk.content for chunk in chunks])

        guide = Guide(
            service_id=service.id,
            title=path.stem,
            original_filename=path.name,
            stored_filename="none",
            content_hash=path.stem,
            byte_size=0,
            status=GuideStatus.READY,
            uploaded_by_id=user.id,
        )
        session.add(guide)
        await session.flush()
        session.add_all(
            GuideChunk(
                guide_id=guide.id,
                service_id=service.id,
                chunk_index=chunk.index,
                content=chunk.content,
                heading="",
                embedding=vector,
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        )
        await session.flush()
    return service.id


# --- Reporting --------------------------------------------------------------


def accuracy_table(
    title: str, answers: Mapping[str, Sequence[str]], results: Sequence[Result]
) -> str:
    rows = [
        f"### {title}",
        "",
        "| Search | Right guide first | In the top 3 | In the top 5 |",
        "|---|---:|---:|---:|",
    ]
    for result in results:
        shares = " | ".join(
            f"{result.found(answers, within):.0%}" for within in (1, 3, 5)
        )
        rows.append(f"| {result.name} | {shares} |")
    return "\n".join(rows)


def refusal_table(result: Result, settings: Settings) -> str:
    guides = settings.RAG_CONTEXT_GUIDES
    rows = [
        f"### And {len(NOT_COVERED)} questions that they do not answer",
        "",
        "Nothing below the floor counts as found. If that leaves nothing, the",
        "question is refused without asking the AI. A higher floor refuses more",
        "of the questions that nothing answers, and loses more of the others.",
        "",
        f"| Floor | Answered: right guide in the top {guides} "
        "| Not answered: refused |",
        "|---|---:|---:|",
    ]
    for floor in FLOORS:
        name = f"{floor:.2f}"
        if floor == settings.RAG_MIN_SIMILARITY:
            name = f"**{name}, as the app does it**"
        rows.append(
            f"| {name} | {result.found(ANSWERED, guides, floor):.0%} "
            f"| {result.refused(NOT_COVERED, floor):.0%} |"
        )
    return "\n".join(rows)


def details(results: Sequence[Result]) -> str:
    """Every question with the best five guides, to see where it goes wrong."""
    lines = []
    answers = ANSWERED | {question: [] for question in NOT_COVERED} | alert_names()
    for question, right in answers.items():
        lines += ["", question, f"    right: {', '.join(right) or 'none of them'}"]
        for result in results:
            best: dict[str, float] = {}
            for hit in result.hits[question]:
                best.setdefault(hit.guide_title, hit.similarity)
            found = ", ".join(
                f"{'*' if title in right else ''}{title} {similarity:.2f}"
                for title, similarity in list(best.items())[:5]
            )
            lines.append(f"    {result.name}: {found}")
    return "\n".join(lines)


# --- Putting it together ----------------------------------------------------


@asynccontextmanager
async def rolled_back_session(settings: Settings) -> AsyncIterator[AsyncSession]:
    """A session in which even commit() is not final.

    The same trick as in the tests: with create_savepoint, a commit only ends a
    savepoint inside the transaction that is rolled back below.
    """
    engine = create_async_engine(settings.sqlalchemy_database_uri)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            async with AsyncSession(
                bind=connection,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            ) as session:
                yield session
            await transaction.rollback()
    finally:
        await engine.dispose()


async def evaluate(settings: Settings) -> list[Result]:
    """The old way, the new way, and the two halves of the new way."""
    async with rolled_back_session(settings) as session:
        model = EmbeddingModel(settings)
        repository = GuideRepository(session)
        guides = GuideService(
            repository, ServiceRepository(session), model, session, settings
        )
        before = await index_like_before(session, model)
        now = await index_like_the_app(session, guides)
        # Postgres does this by itself after a minute. Without it, it does not
        # know yet how small these tables are, and takes the approximate index
        # where it would normally compare with every chunk. That is still a
        # good search, but not the same numbers every time.
        await session.execute(text("ANALYZE services, guides, guide_chunks"))

        async def as_before(question: str) -> list[SearchHit]:
            # The question exactly as it was typed, embedded like a document.
            (vector,) = await model.aembed_documents([question])
            return await repository.search_by_meaning(
                vector, service_id=before, limit=CANDIDATES
            )

        async def by_meaning(question: str) -> list[SearchHit]:
            vector = await model.aembed_query(spell_out(question))
            return await repository.search_by_meaning(
                vector, service_id=now, limit=CANDIDATES
            )

        async def by_words(question: str) -> list[SearchHit]:
            vector = await model.aembed_query(spell_out(question))
            return await repository.search_by_words(
                both_spellings(question), vector, service_id=now, limit=CANDIDATES
            )

        async def by_both(question: str) -> list[SearchHit]:
            return await guides.search(
                question, service_id=now, limit=2 * CANDIDATES, min_similarity=0.0
            )

        return [
            await ask_everything("The first version of this app", as_before),
            await ask_everything("Only by meaning", by_meaning),
            await ask_everything("Only by words", by_words),
            await ask_everything("**Both, as the app does it now**", by_both),
        ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--details", action="store_true")
    arguments = parser.parse_args()

    with tempfile.TemporaryDirectory() as folder:
        settings = get_settings().model_copy(update={"UPLOAD_DIR": folder})
        results = asyncio.run(evaluate(settings))

    # The tables are Markdown on stdout, so CI can put them on its summary page.
    # Everything else goes to stderr and stays in the log.
    print(
        accuracy_table(
            f"{len(ANSWERED)} questions that the guides answer", ANSWERED, results
        ),
        accuracy_table(
            f"The names of all {len(alert_names())} alerts, typed as they are",
            alert_names(),
            results,
        ),
        refusal_table(results[-1], settings),
        sep="\n\n",
    )
    if arguments.details:
        print(details(results), file=sys.stderr)

    reached = results[-1].found(
        ANSWERED, settings.RAG_CONTEXT_GUIDES, settings.RAG_MIN_SIMILARITY
    )
    if reached < MINIMUM:
        print(
            f"\nWorse than before: {reached:.0%}, and it has to be {MINIMUM:.0%}.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
