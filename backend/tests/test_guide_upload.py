"""Uploading a guide: what is accepted, what is refused, and trying again.

Failure messages tell people to upload the file again. For a while that was
impossible: the failed row counted as a duplicate, the retry was refused, and
with no delete endpoint that PDF could never be attached to that service.

The embedding model is replaced with a constant vector. These tests are about
which uploads are accepted, not about search quality.
"""

from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import BusinessRuleError, ConflictError
from app.core.text import storable
from app.models.guide import Guide, GuideChunk, GuideStatus
from app.models.service import Service, ServiceCriticality, ServiceStatus, ServiceType
from app.models.user import User, UserRole
from app.repositories.guide import GuideRepository
from app.repositories.service import ServiceRepository
from app.services.guide import GuideService, recognise

pytestmark = pytest.mark.integration


def tiny_pdf(text: str) -> bytes:
    """The smallest PDF with a real text layer, so parsing genuinely runs."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1)
    return out + b"startxref\n%d\n%%%%EOF\n" % xref


PDF = tiny_pdf("Roll back if more than 5 percent of requests fail.")


class ConstantEmbeddings:
    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * 383 for _ in texts]


@pytest.fixture
async def target(db_session: AsyncSession) -> tuple[Service, User]:
    user = User(
        email="uploader@example.com",
        full_name="Test Uploader",
        password_hash="x" * 60,
        role=UserRole.LEAD,
        is_active=True,
    )
    service = Service(
        slug="checkout-api",
        name="Checkout API",
        service_type=ServiceType.API,
        status=ServiceStatus.HEALTHY,
        criticality=ServiceCriticality.MEDIUM,
        team="Payments",
    )
    db_session.add_all([user, service])
    await db_session.flush()
    return service, user


@pytest.fixture
def guides(db_session: AsyncSession, tmp_path: Path) -> GuideService:
    return GuideService(
        GuideRepository(db_session),
        ServiceRepository(db_session),
        ConstantEmbeddings(),
        db_session,
        Settings(
            _env_file=None,
            JWT_SECRET_KEY="unit-test-secret",
            UPLOAD_DIR=str(tmp_path),
        ),
    )


async def upload(
    guides: GuideService,
    target: tuple[Service, User],
    title: str | None = None,
    *,
    filename: str = "checkout.pdf",
    content: bytes = PDF,
) -> Guide:
    service, user = target
    return await guides.upload(
        service.id, filename=filename, content=content, title=title, uploaded_by=user
    )


async def set_status(
    session: AsyncSession, guide: Guide, status: GuideStatus
) -> None:
    guide.status = status
    guide.error_message = "It broke." if status is GuideStatus.FAILED else None
    await session.commit()


# --- What kind of file it is ------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "content", "kind"),
    [
        ("guide.pdf", PDF, ".pdf"),
        ("guide.md", PDF, ".pdf"),                         # the name is wrong
        ("guide.md", b"# Restart", ".md"),
        ("GUIDE.MD", b"# Restart", ".md"),
        ("guide.markdown", b"# Restart", ".md"),
        ("guide.txt", "Neustart \u2013 bitte".encode(), ".md"),
        ("guide.md", b"\xef\xbb\xbf# From Notepad", ".md"),   # byte order mark
    ],
)
def test_the_content_decides_what_a_file_is(
    filename: str, content: bytes, kind: str
) -> None:
    assert recognise(filename, content) == kind


@pytest.mark.parametrize(
    ("filename", "content", "advice"),
    [
        ("guide.pdf", b"# Restart", "not a PDF"),
        ("guide.docx", b"PK\x03\x04", "PDF and Markdown"),
        ("deploy.sh", b"rm -rf /", "PDF and Markdown"),
        ("guide", b"# Restart", "PDF and Markdown"),
        ("photo.md", b"\x89PNG\r\n\x1a\n\x00\x00", "not plain text"),
        ("program.md", b"MZ\x00\x00text", "not plain text"),
        ("guide.md", "# Neustart".encode("utf-16"), "UTF-8"),
        ("guide.md", "Größe".encode("latin-1"), "UTF-8"),
    ],
)
def test_anything_else_is_refused_and_says_what_to_do(
    filename: str, content: bytes, advice: str
) -> None:
    with pytest.raises(BusinessRuleError, match=advice):
        recognise(filename, content)


async def test_a_markdown_guide_is_stored_section_by_section(
    guides: GuideService, target: tuple[Service, User], db_session: AsyncSession
) -> None:
    text = b"# Checkout\n\n## Meaning\nIt is down.\n\n## Mitigation\nRoll back.\n"

    guide = await upload(guides, target, filename="checkout.md", content=text)
    assert guide.stored_filename.endswith(".md")
    assert guide.title == "checkout"

    guide = await guides.process(guide.id)

    assert guide.status is GuideStatus.READY
    assert guide.page_count is None, "Markdown has no pages, not zero pages"
    chunks = (
        await db_session.scalars(
            select(GuideChunk)
            .where(GuideChunk.guide_id == guide.id)
            .order_by(GuideChunk.chunk_index)
        )
    ).all()
    assert [(chunk.section, chunk.content) for chunk in chunks] == [
        ("Meaning", "It is down."),
        ("Mitigation", "Roll back."),
    ]
    assert chunks[0].page_number is None


async def test_a_file_with_nothing_in_it_fails_and_says_so(
    guides: GuideService, target: tuple[Service, User]
) -> None:
    """Headings alone are what a new guide looks like before it is written."""
    guide = await upload(
        guides, target, filename="todo.md", content=b"# Checkout\n\n## Meaning\n"
    )

    with pytest.raises(BusinessRuleError, match="no text"):
        await guides.process(guide.id)

    assert (await guides.get(guide.id)).status is GuideStatus.FAILED


async def test_one_broken_letter_does_not_fail_a_whole_pdf(
    guides: GuideService, target: tuple[Service, User], db_session: AsyncSession
) -> None:
    """The octal escape is how a PDF writes a zero byte. It reads as text, and
    then Postgres refuses it."""
    guide = await upload(guides, target, content=tiny_pdf("Roll \\000back."))

    guide = await guides.process(guide.id)

    assert guide.status is GuideStatus.READY
    assert await db_session.scalar(select(GuideChunk.content)) == "Roll back."


def test_half_a_character_is_left_out() -> None:
    """The other thing that broken font tables produce."""
    assert storable("x\ud835y") == "xy"
    assert storable("Größe › 日本 🔥") == "Größe › 日本 🔥"


# --- Uploading it again -----------------------------------------------------


async def test_a_failed_guide_can_be_uploaded_again(
    guides: GuideService,
    target: tuple[Service, User],
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """THE BUG THIS FILE WAS WRITTEN FOR, followed through to the end: the
    retry is accepted, and it genuinely becomes searchable."""
    first = await upload(guides, target, title="Checkout runbook")
    await set_status(db_session, first, GuideStatus.FAILED)
    # The stored copy going missing is itself a reason to fail, so the retry
    # has to put the file back rather than assume it is there.
    (tmp_path / first.stored_filename).unlink()

    second = await upload(guides, target)

    assert second.id == first.id
    assert second.status is GuideStatus.PENDING
    assert second.error_message is None
    assert second.title == "Checkout runbook"

    done = await guides.process(second.id)

    assert done.status is GuideStatus.READY
    assert await GuideRepository(db_session).count_chunks(done.id) == 1


@pytest.mark.parametrize(
    "status", [GuideStatus.PENDING, GuideStatus.PROCESSING, GuideStatus.READY]
)
async def test_a_guide_that_has_not_failed_is_still_a_duplicate(
    status: GuideStatus,
    guides: GuideService,
    target: tuple[Service, User],
    db_session: AsyncSession,
) -> None:
    """The check that was too broad must not become too narrow. Accepting any
    of these would index the same document twice."""
    guide = await upload(guides, target)
    await set_status(db_session, guide, status)

    with pytest.raises(ConflictError):
        await upload(guides, target)


async def test_only_one_of_two_simultaneous_retries_wins(
    guides: GuideService, target: tuple[Service, User], db_session: AsyncSession
) -> None:
    """Two people click retry together. Both being queued would store every
    chunk twice, and nothing downstream would notice."""
    guide = await upload(guides, target)
    await set_status(db_session, guide, GuideStatus.FAILED)
    repository = GuideRepository(db_session)

    assert await repository.claim_failed(guide.id) is True
    assert await repository.claim_failed(guide.id) is False
