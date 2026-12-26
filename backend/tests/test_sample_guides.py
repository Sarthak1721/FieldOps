"""The guides that come with the project.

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
from app.services.chunking import split_markdown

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
