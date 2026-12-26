"""Finding the right pieces: both searches together, then the whole guide.

Real Postgres and a made-up model. The model turns a text into a direction, in
degrees, that is written down in each test. Similarity is the cosine of the
angle between two of them:

     0 degrees apart   1.00   the same
    30                 0.87   close
    50                 0.64   just above the floor of 0.6
    90                 0.00   nothing to do with each other
"""

import math
from collections.abc import Sequence

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.models.guide import Guide, GuideStatus
from app.models.service import Service, ServiceCriticality, ServiceType
from app.models.user import User, UserRole
from app.repositories.guide import GuideRepository, SearchHit
from app.repositories.service import ServiceRepository
from app.services.guide import GuideService

pytestmark = pytest.mark.integration


class Compass:
    """An embedding model whose opinions are written down in advance."""

    def __init__(self) -> None:
        self.directions: dict[str, float] = {}
        self.seen: list[str] = []

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        self.seen += texts
        return [self._vector(text) for text in texts]

    async def aembed_query(self, text: str) -> list[float]:
        return (await self.aembed_documents([text]))[0]

    def _vector(self, text: str) -> list[float]:
        for part, degrees in self.directions.items():
            if part in text:
                angle = math.radians(degrees)
                return [math.cos(angle), math.sin(angle)] + [0.0] * 382
        raise AssertionError(f"This test says nothing about {text!r}")


class Library:
    """The real GuideService, with a short way to add a guide to it."""

    def __init__(self, session: AsyncSession, upload_dir: str, model: Compass) -> None:
        self._session = session
        self.model = model
        self.guides = GuideService(
            GuideRepository(session),
            ServiceRepository(session),
            model,
            session,
            Settings(
                _env_file=None,
                JWT_SECRET_KEY="unit-test-secret",
                UPLOAD_DIR=upload_dir,
                RAG_WHOLE_GUIDE_CHARS=200,
                RAG_CONTEXT_CHUNKS=2,
            ),
        )

    async def add(self, title: str, text: str, **directions: float) -> Guide:
        """One Markdown guide, uploaded and indexed like any other."""
        user = User(
            email=f"{title.lower()}@example.com",
            full_name="Uploader",
            password_hash="x" * 60,
            role=UserRole.LEAD,
            is_active=True,
        )
        service = Service(
            slug=title.lower(),
            name=title,
            service_type=ServiceType.API,
            criticality=ServiceCriticality.MEDIUM,
            team="Platform",
        )
        self._session.add_all([user, service])
        await self._session.flush()

        guide = await self.guides.upload(
            service.id,
            filename=f"{title}.md",
            content=text.encode(),
            title=None,
            uploaded_by=user,
        )
        self.model.directions.update(directions)
        await self.guides.process(guide.id)
        assert guide.status is GuideStatus.READY
        return guide


@pytest.fixture
def library(db_session: AsyncSession, tmp_path: object) -> Library:
    return Library(db_session, str(tmp_path), Compass())


def texts(hits: Sequence[SearchHit]) -> list[str]:
    return [hit.content for hit in hits]


# --- Both searches together -------------------------------------------------


async def test_a_question_in_other_words_finds_the_guide(library: Library) -> None:
    """What the search by meaning is for: not one word in common."""
    await library.add("CrashLoop", "The container exits.", container=10)
    library.model.directions["keeps restarting"] = 0

    hits = await library.guides.search("My pod keeps restarting")

    assert texts(hits) == ["The container exits."]


async def test_an_exact_error_message_wins(library: Library) -> None:
    """What the search by words is for. A model can be wrong about a message
    like this, and here it finds another guide slightly closer."""
    await library.add("Slow", "Writes take long.", Writes=10)
    await library.add("Quota", "Says mvcc: database space exceeded.", mvcc=20)
    library.model.directions["space exceeded"] = 0

    hits = await library.guides.search("etcdserver: mvcc: database space exceeded")

    assert texts(hits) == ["Says mvcc: database space exceeded.", "Writes take long."]


async def test_the_name_of_an_alert_finds_its_guide(library: Library) -> None:
    """Typed as it is, or as a person would say it."""
    await library.add("KubeAPIDown", "Look at the control plane.", control=20)
    await library.add("KubeletDown", "Look at the node.", node=10)
    library.model.directions |= {"API": 0, "api": 0}

    for question in ("KubeAPIDown", "the kube api is down", "APIDown"):
        hits = await library.guides.search(question)
        assert hits[0].guide_title == "KubeAPIDown", question

    # The model gets to see the question in the same words as the guides.
    assert library.model.seen[-1] == "API Down"


async def test_sharing_a_word_is_not_enough(library: Library) -> None:
    """THE FLOOR HOLDS FOR BOTH SEARCHES.

    "How do I file my tax return?" shares a word with a guide about return
    codes. Without this, that guide would go to the model as evidence, and the
    refusal that /ask promises would depend on nobody using a common word.
    """
    await library.add("Exit", "The return code is 137.", code=90)
    library.model.directions["tax"] = 0

    assert await library.guides.search("How do I file my tax return?") == []

    # The control: the search by words did find it. Only the floor is in the way.
    hits = await library.guides.search(
        "How do I file my tax return?", min_similarity=0.0
    )
    assert texts(hits) == ["The return code is 137."]


async def test_irrelevant_hits_do_not_use_up_the_limit(library: Library) -> None:
    """Asked for one, the search must return the best RELEVANT one. The noise is
    ahead when the two rankings are merged, so counting first and discarding
    afterwards would leave nothing."""
    await library.add("Signal", "No space left on the volume.", volume=10)
    await library.add("Noise", "disk disk disk", **{"disk disk": 90})
    library.model.directions["my disk"] = 0

    hits = await library.guides.search("my disk is full", limit=1)

    assert texts(hits) == ["No space left on the volume."]


async def test_every_piece_is_searched_together_with_its_name(
    library: Library,
) -> None:
    """"Restart it." could come from any guide. What the model gets to see says
    which one, in words that it knows; what people get to see does not change."""
    await library.add(
        "KubePodCrashLooping", "# KubePodCrashLooping\n## Mitigation\nRestart it.",
        Restart=0,
    )

    assert library.model.seen == ["Kube Pod Crash Looping › Mitigation\n\nRestart it."]
    (hit,) = await library.guides.search("Restart")
    assert (hit.section, hit.content) == ("Mitigation", "Restart it.")


async def test_searching_in_an_unknown_service_is_an_error(library: Library) -> None:
    with pytest.raises(NotFoundError):
        await library.guides.search("anything", service_id=999_999)


# --- What an answer is built from -------------------------------------------


async def evidence(
    library: Library, *, max_guides: int = 3, min_similarity: float = 0.6
) -> list[SearchHit]:
    library.model.directions["What now"] = 0
    return await library.guides.find_evidence(
        "What now?", max_guides=max_guides, min_similarity=min_similarity
    )


async def test_a_short_guide_is_read_whole_and_in_order(library: Library) -> None:
    """THE FIX IS RARELY WHERE THE PROBLEM IS DESCRIBED. The question matches
    "Meaning", and the answer is in "Mitigation"."""
    await library.add(
        "Disk",
        "## Impact\nWrites fail.\n## Meaning\nIt is full.\n## Mitigation\nDelete logs.",
        Impact=90, Meaning=10, Mitigation=80,
    )

    pieces = await evidence(library)

    assert texts(pieces) == ["Writes fail.", "It is full.", "Delete logs."]
    # Only what was found by itself says how close it is.
    assert [piece.similarity is not None for piece in pieces] == [False, True, False]


async def test_of_a_long_guide_only_the_best_pieces_are_used(
    library: Library,
) -> None:
    """At most RAG_CONTEXT_CHUNKS of them, which is 2 in this file."""
    await library.add(
        "Long",
        "## Third\nC.\n## First\nA.\n## Second\nB.\n## Other\n" + "Long ago. " * 30,
        Third=40, First=10, Second=20, Other=90,
    )

    assert texts(await evidence(library)) == ["A.", "B."]


async def test_one_guide_cannot_take_every_place(library: Library) -> None:
    """ALL FOUR pieces of the wrong guide are closer than the right one. Counted
    in pieces, a limit of two would never get past the first guide."""
    await library.add(
        "Wrong",
        "## A\nNo.\n## B\nNo.\n## C\nNo.\n## D\nNo.",
        **{"Wrong": 10},
    )
    await library.add("Right", "Yes.", Right=20)

    pieces = await evidence(library, max_guides=2)

    assert texts(pieces) == ["No."] * 4 + ["Yes."]


async def test_only_the_best_guides_are_used_best_first(library: Library) -> None:
    """Whatever their ids are, and with the pieces of each kept together."""
    await library.add("Third", "Five.", Five=40)
    await library.add("Second", "## A\nThree.\n## B\nFour.", Three=30, Four=35)
    await library.add("First", "## A\nOne.\n## B\nTwo.", One=10, Two=32)

    pieces = await evidence(library, max_guides=2)

    assert texts(pieces) == ["One.", "Two.", "Three.", "Four."]


async def test_no_relevant_piece_means_no_evidence(library: Library) -> None:
    """A SHORT GUIDE MUST NOT SNEAK IN AS A WHOLE. This is the refusal rule: the
    model is only called if this list is not empty."""
    await library.add("Unrelated", "## A\nOne.\n## B\nTwo.", One=80, Two=90)

    assert await evidence(library) == []

    # The control: without the floor, the same question finds the whole guide.
    assert texts(await evidence(library, min_similarity=0.0)) == ["One.", "Two."]
