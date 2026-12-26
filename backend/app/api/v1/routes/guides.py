"""Guide upload and search."""

from typing import Annotated

from fastapi import (
    APIRouter,
    File,
    Form,
    Path,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse

from app.api.deps import (
    AnyAuthenticatedUser,
    CurrentLead,
    GuideServiceDep,
    SettingsDep,
)
from app.core.exceptions import BusinessRuleError
from app.schemas.guide import (
    GuideRead,
    GuideSection,
    SearchRequest,
    SearchResponse,
    SearchResult,
)

router = APIRouter(tags=["guides"])

ServiceIdPath = Annotated[int, Path(ge=1)]
GuideIdPath = Annotated[int, Path(ge=1)]


@router.post(
    "/services/{service_id}/guides",
    response_model=GuideRead,
    # 202 ACCEPTED, not 201 CREATED.
    #
    # 201 promises the resource is ready. Here the row exists but is not yet
    # searchable — parsing and embedding a 200-page guide takes tens of
    # seconds. 202 means precisely "accepted for processing, not finished",
    # and the status field tells the client when to stop polling.
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload a guide (PDF or Markdown)",
    responses={
        403: {"description": "Requires lead or admin."},
        404: {"description": "No such service."},
        409: {"description": "This document is already attached."},
        413: {"description": "File too large."},
        422: {"description": "Not a PDF or Markdown, or empty."},
    },
)
async def upload_guide(
    service_id: ServiceIdPath,
    guides: GuideServiceDep,
    settings: SettingsDep,
    uploader: CurrentLead,
    file: Annotated[UploadFile, File(description="A PDF or a .md file.")],
    title: Annotated[str | None, Form(max_length=300)] = None,
) -> GuideRead:
    """Accept a guide and queue it for indexing.

    LEADS AND ADMINS ONLY. Guides are the evidence base every future
    answer is grounded in — anyone who can upload one can influence what the
    system tells every engineer. That is a higher bar than opening an
    incident.

    THE SIZE CHECK HAPPENS WHILE STREAMING, before the whole body is in
    memory. Reading first and checking afterwards means a 2GB upload is
    already resident when you reject it — the check would be the denial of
    service it exists to prevent.
    """
    chunks: list[bytes] = []
    total = 0
    while data := await file.read(64 * 1024):
        total += len(data)
        if total > settings.MAX_UPLOAD_BYTES:
            # Stop reading immediately. We have consumed 64KB more than the
            # limit and not a byte beyond.
            raise BusinessRuleError(
                f"File exceeds the "
                f"{settings.MAX_UPLOAD_BYTES // (1024 * 1024)}MB limit."
            )
        chunks.append(data)

    guide = await guides.upload(
        service_id,
        filename=file.filename or "guide.pdf",
        content=b"".join(chunks),
        title=title,
        uploaded_by=uploader,
    )

    # NOTHING TO HAND OVER. The row is committed with status PENDING, and that
    # row IS the job: the worker process picks it up within a second or so.
    # See app/worker.py for why the work does not happen here.
    return GuideRead.model_validate(guide)


@router.get(
    "/services/{service_id}/guides",
    response_model=list[GuideRead],
    status_code=status.HTTP_200_OK,
    summary="List a service's guides",
    responses={404: {"description": "No such service."}},
)
async def list_guides(
    service_id: ServiceIdPath,
    guides: GuideServiceDep,
    _user: AnyAuthenticatedUser,
) -> list[GuideRead]:
    """Includes ingestion status, so a client can poll after uploading."""
    items = await guides.list_for_service(service_id)
    return [GuideRead.model_validate(guide) for guide in items]


@router.get(
    "/guides/{guide_id}",
    response_model=GuideRead,
    status_code=status.HTTP_200_OK,
    summary="Get one guide",
    responses={404: {"description": "No such guide."}},
)
async def get_guide(
    guide_id: GuideIdPath,
    guides: GuideServiceDep,
    _user: AnyAuthenticatedUser,
) -> GuideRead:
    """The polling endpoint: watch `status` move pending → ready or failed."""
    guide = await guides.get(guide_id)
    return GuideRead.model_validate(guide)


@router.get(
    "/guides/{guide_id}/text",
    response_model=list[GuideSection],
    status_code=status.HTTP_200_OK,
    summary="Read a Markdown guide",
    responses={
        404: {"description": "No such guide."},
        422: {"description": "It is a PDF, or its file is missing."},
    },
)
async def read_guide(
    guide_id: GuideIdPath,
    guides: GuideServiceDep,
    _user: AnyAuthenticatedUser,
) -> list[GuideSection]:
    """All of it, section by section. Also before it has been indexed."""
    return [
        GuideSection(name=name, text=text) for name, text in await guides.read(guide_id)
    ]


@router.get(
    "/guides/{guide_id}/file",
    response_class=FileResponse,
    status_code=status.HTTP_200_OK,
    summary="Download a guide",
    responses={
        404: {"description": "No such guide."},
        422: {"description": "Its file is missing."},
    },
)
async def download_guide(
    guide_id: GuideIdPath,
    guides: GuideServiceDep,
    _user: AnyAuthenticatedUser,
) -> FileResponse:
    """Exactly what was uploaded. This is how a PDF is read: with its pictures and
    tables, and with commands that nobody has taken apart and put together again.
    """
    guide, path = await guides.file(guide_id)
    return FileResponse(
        path,
        filename=guide.original_filename,
        # WE SAY WHAT IT IS, and the browser is not to have ideas of its own. A
        # Markdown file may well contain a whole web page with a script in it.
        media_type="application/pdf" if guide.is_pdf else "text/plain",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.post(
    "/guides/search",
    response_model=SearchResponse,
    status_code=status.HTTP_200_OK,
    summary="Search the indexed guides",
    responses={404: {"description": "No such service."}},
)
async def search_guides(
    payload: SearchRequest,
    guides: GuideServiceDep,
    _user: AnyAuthenticatedUser,
) -> SearchResponse:
    """Find passages by MEANING and by WORDS at the same time.

    "the pod keeps restarting" finds a paragraph about containers in a crash
    loop, although the two share almost no words. And an error message copied
    from a log finds the one guide that mentions it.

    Any authenticated user may search: reading documentation is the core
    thing an engineer needs the system for.

    A POST despite being a read, because the query can be long, can need
    escaping, and should not be sitting in every proxy access log between here
    and the client.
    """
    hits = await guides.search(
        payload.query,
        service_id=payload.service_id,
        limit=payload.limit,
        min_similarity=payload.min_similarity,
    )

    return SearchResponse(
        query=payload.query,
        results=[
            SearchResult(
                chunk_id=hit.chunk_id,
                guide_id=hit.guide_id,
                guide_title=hit.guide_title,
                page_number=hit.page_number,
                section=hit.section,
                content=hit.content,
                similarity=round(hit.similarity, 4),
            )
            for hit in hits
        ],
        total=len(hits),
    )
