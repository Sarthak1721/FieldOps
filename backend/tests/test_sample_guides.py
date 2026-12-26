"""The guides that come with the project, and the questions asked about them.

Somebody else wrote most of these guides, which makes them the best test there
is for the code that reads guides. Nobody tidied them up for it.
"""

from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import seed
from app.core import config
from app.models.guide import Guide, GuideStatus
from app.models.service import Service, ServiceCriticality, ServiceType
from app.models.user import User, UserRole
from app.repositories.guide import SearchHit
from app.services.chunking import split_markdown
from evaluation.questions import ANSWERED, NOT_COVERED
from evaluation.run import Result, guide_files

FILES = sorted(seed.SAMPLE_GUIDES.glob("*/*.md"))


# --- Reading them -----------------------------------------------------------


def lost_lines(text: str, title: str) -> list[str]:
    """Every line of a guide that did not make it into any chunk."""
    chunks = split_markdown(text, title=title, chunk_size=1000)
    assert chunks, title
    assert all(len(chunk.content) <= 4000 for chunk in chunks), title

    kept = " ".join(f"{chunk.section or ''} {chunk.content}" for chunk in chunks)
    body = text.split("\n---\n", 1)[1] if text.startswith("---\n") else text
    for tag in ("<details>", "</details>", "<summary>", "</summary>"):
        body = body.replace(tag, "")
    return [
        line
        for line in body.splitlines()
        # A heading with nothing below it is left out on purpose.
        if line.strip() and not line.startswith("#") and line.strip() not in kept
    ]


def test_every_word_of_every_guide_can_be_found() -> None:
    """A section that gets lost on the way in is missed by nobody. The search
    just never finds it."""
    lost = {
        path.stem: lines
        for path in FILES
        if (lines := lost_lines(path.read_text(encoding="utf-8"), path.stem))
    }

    assert len(FILES) == 110
    assert lost == {}


# --- Loading them -----------------------------------------------------------


@pytest.mark.integration
async def test_loading_the_guides_twice_adds_them_once(
    db_session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = config.get_settings().model_copy(update={"UPLOAD_DIR": str(tmp_path)})
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    lead = User(
        email="lead@example.com",
        full_name="Lead",
        password_hash="x" * 60,
        role=UserRole.LEAD,
    )
    folders = sorted({path.parent.name for path in FILES})
    services = [
        Service(
            slug=slug,
            name=slug,
            service_type=ServiceType.SERVER,
            criticality=ServiceCriticality.LOW,
            team="Platform",
        )
        for slug in folders
    ]
    # Somebody removed this one. Its guides must not bring it back.
    services[0].deleted_at = func.now()
    db_session.add_all([lead, *services])
    await db_session.flush()
    expected = sum(path.parent.name != folders[0] for path in FILES)

    assert await seed.add_guides(db_session, uploaded_by=lead) == expected
    assert await seed.add_guides(db_session, uploaded_by=lead) == 0

    queued = await db_session.scalar(
        select(func.count()).where(Guide.status == GuideStatus.PENDING)
    )
    assert queued == expected
    assert len(list(tmp_path.iterdir())) == expected


# --- Asking about them ------------------------------------------------------


def test_every_question_can_be_answered_by_a_guide_that_exists() -> None:
    """A right answer with a typo in it would count as a miss forever, and look
    like a weakness of the search."""
    titles = {path.stem for path in guide_files()}
    right = {title for answers in ANSWERED.values() for title in answers}

    assert right <= titles
    assert not set(NOT_COVERED) & set(ANSWERED)


def hit(title: str, similarity: float) -> SearchHit:
    return SearchHit(
        chunk_id=0,
        guide_id=0,
        guide_title=title,
        page_number=None,
        section=None,
        content="",
        similarity=similarity,
    )


def test_places_are_counted_in_guides(monkeypatch: pytest.MonkeyPatch) -> None:
    """Three pieces of one wrong guide are one place, not three."""
    monkeypatch.setattr(
        "evaluation.run.ANSWERED", {"late": ["Right"], "never": ["Right"]}
    )
    monkeypatch.setattr("evaluation.run.NOT_COVERED", ["tax", "weather"])
    wrong = [hit("Wrong", 0.8)] * 3
    result = Result(
        name="",
        hits={
            "late": [*wrong, hit("Right", 0.65), hit("Right", 0.9)],
            "never": wrong,
            "tax": [hit("Wrong", 0.62)],
            "weather": [],
        },
    )

    assert result.place("late") == 2
    assert result.place("never") is None
    assert (result.found(within=1), result.found(within=2)) == (0, 0.5)
    # Below the floor does not count. The second piece of the guide still does.
    assert result.place("late", floor=0.7) == 2
    assert result.place("late", floor=0.95) is None
    assert (result.refused(floor=0.6), result.refused(floor=0.7)) == (0.5, 1)
