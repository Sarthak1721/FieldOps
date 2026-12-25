"""Uploading a manual, and above all uploading it AGAIN.

Failure messages tell people to upload the file again. For a while that was
impossible: the failed row counted as a duplicate, the retry was refused, and
with no delete endpoint that PDF could never be attached to that asset.

The embedding model is replaced with a constant vector. These tests are about
which uploads are accepted, not about search quality.
"""

from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import ConflictError
from app.models.asset import Asset, AssetCriticality, AssetStatus, AssetType
from app.models.manual import Manual, ManualStatus
from app.models.user import User, UserRole
from app.repositories.asset import AssetRepository
from app.repositories.manual import ManualRepository
from app.services.manual import ManualService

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


PDF = tiny_pdf("Stop the drive if the bearing housing exceeds 85 C under load.")


class ConstantEmbeddings:
    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * 383 for _ in texts]


@pytest.fixture
async def pump(db_session: AsyncSession) -> tuple[Asset, User]:
    user = User(
        email="uploader@example.com",
        full_name="Test Uploader",
        password_hash="x" * 60,
        role=UserRole.SUPERVISOR,
        is_active=True,
    )
    asset = Asset(
        tag="PUMP-1",
        name="Feed Pump",
        asset_type=AssetType.PUMP,
        status=AssetStatus.OPERATIONAL,
        criticality=AssetCriticality.MEDIUM,
        location="Test Bay",
    )
    db_session.add_all([user, asset])
    await db_session.flush()
    return asset, user


@pytest.fixture
def service(db_session: AsyncSession, tmp_path: Path) -> ManualService:
    return ManualService(
        ManualRepository(db_session),
        AssetRepository(db_session),
        ConstantEmbeddings(),
        db_session,
        Settings(
            _env_file=None,
            JWT_SECRET_KEY="unit-test-secret",
            UPLOAD_DIR=str(tmp_path),
        ),
    )


async def upload(
    service: ManualService, pump: tuple[Asset, User], title: str | None = None
) -> Manual:
    asset, user = pump
    return await service.upload(
        asset.id, filename="pump.pdf", content=PDF, title=title, uploaded_by=user
    )


async def set_status(
    session: AsyncSession, manual: Manual, status: ManualStatus
) -> None:
    manual.status = status
    manual.error_message = "It broke." if status is ManualStatus.FAILED else None
    await session.commit()


async def test_a_failed_manual_can_be_uploaded_again(
    service: ManualService,
    pump: tuple[Asset, User],
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    """THE BUG THIS FILE WAS WRITTEN FOR, followed through to the end: the
    retry is accepted, and it genuinely becomes searchable."""
    first = await upload(service, pump, title="Feed Pump Manual")
    await set_status(db_session, first, ManualStatus.FAILED)
    # The stored copy going missing is itself a reason to fail, so the retry
    # has to put the file back rather than assume it is there.
    (tmp_path / first.stored_filename).unlink()

    second = await upload(service, pump)

    assert second.id == first.id
    assert second.status is ManualStatus.PENDING
    assert second.error_message is None
    assert second.title == "Feed Pump Manual"

    done = await service.process(second.id)

    assert done.status is ManualStatus.READY
    assert await ManualRepository(db_session).count_chunks(done.id) == 1


@pytest.mark.parametrize(
    "status", [ManualStatus.PENDING, ManualStatus.PROCESSING, ManualStatus.READY]
)
async def test_a_manual_that_has_not_failed_is_still_a_duplicate(
    status: ManualStatus,
    service: ManualService,
    pump: tuple[Asset, User],
    db_session: AsyncSession,
) -> None:
    """The check that was too broad must not become too narrow. Accepting any
    of these would index the same document twice."""
    manual = await upload(service, pump)
    await set_status(db_session, manual, status)

    with pytest.raises(ConflictError):
        await upload(service, pump)


async def test_only_one_of_two_simultaneous_retries_wins(
    service: ManualService, pump: tuple[Asset, User], db_session: AsyncSession
) -> None:
    """Two people click retry together. Both being queued would store every
    chunk twice, and nothing downstream would notice."""
    manual = await upload(service, pump)
    await set_status(db_session, manual, ManualStatus.FAILED)
    repository = ManualRepository(db_session)

    assert await repository.claim_failed(manual.id) is True
    assert await repository.claim_failed(manual.id) is False
