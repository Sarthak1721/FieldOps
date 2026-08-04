"""Manual upload and semantic search."""

import logging
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    File,
    Form,
    Path,
    UploadFile,
    status,
)

from app.api.deps import (
    AnyAuthenticatedUser,
    CurrentSupervisor,
    ManualServiceDep,
    SettingsDep,
)
from app.core.exceptions import BusinessRuleError
from app.schemas.manual import (
    ManualRead,
    SearchRequest,
    SearchResponse,
    SearchResult,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["manuals"])

AssetIdPath = Annotated[int, Path(ge=1)]
ManualIdPath = Annotated[int, Path(ge=1)]


@router.post(
    "/assets/{asset_id}/manuals",
    response_model=ManualRead,
    # 202 ACCEPTED, not 201 CREATED.
    #
    # 201 promises the resource is ready. Here the row exists but is not yet
    # searchable — parsing and embedding a 200-page manual takes tens of
    # seconds. 202 means precisely "accepted for processing, not finished",
    # and the status field tells the client when to stop polling.
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload an equipment manual (PDF)",
    responses={
        403: {"description": "Requires supervisor or admin."},
        404: {"description": "No such asset."},
        409: {"description": "This document is already attached."},
        413: {"description": "File too large."},
        422: {"description": "Not a PDF, or empty."},
    },
)
async def upload_manual(
    asset_id: AssetIdPath,
    background_tasks: BackgroundTasks,
    service: ManualServiceDep,
    settings: SettingsDep,
    uploader: CurrentSupervisor,
    file: Annotated[UploadFile, File(description="The PDF.")],
    title: Annotated[str | None, Form(max_length=300)] = None,
) -> ManualRead:
    """Accept a PDF and queue it for indexing.

    SUPERVISORS AND ADMINS ONLY. Manuals are the evidence base every future
    answer is grounded in — anyone who can upload one can influence what the
    system tells every technician. That is a higher bar than logging an
    inspection.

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

    manual = await service.upload(
        asset_id,
        filename=file.filename or "manual.pdf",
        content=b"".join(chunks),
        title=title,
        uploaded_by=uploader,
    )

    # BackgroundTasks runs AFTER the response is sent, in the same process.
    #
    # Honest about what that means: if the process restarts mid-task, the
    # work is lost and the manual sits at PENDING forever. It does not
    # survive a deploy, it does not retry, and it competes for the same event
    # loop as live requests.
    #
    # A real queue — Celery, arq, RQ — fixes all three, and Phase 8 revisits
    # it. BackgroundTasks is right for now because it is one line and the
    # failure mode is visible in the status column rather than hidden.
    background_tasks.add_task(_process_safely, service, manual.id)

    return ManualRead.model_validate(manual)


async def _process_safely(service: ManualServiceDep, manual_id: int) -> None:
    """Run processing, swallowing the exception after it is recorded.

    The service already writes the failure to `error_message` and re-raises.
    Re-raising inside a BackgroundTask logs an unhandled exception against a
    request that has already returned 202 — noise that looks like a live
    request failing when it is not.

    The error is not lost: it is in the database, where the client can see
    it, and in the logs from the service's own logger.exception.
    """
    try:
        await service.process(manual_id)
    except Exception:  # noqa: BLE001 - already logged and persisted
        logger.info("Background processing failed for manual id=%s", manual_id)


@router.get(
    "/assets/{asset_id}/manuals",
    response_model=list[ManualRead],
    status_code=status.HTTP_200_OK,
    summary="List an asset's manuals",
    responses={404: {"description": "No such asset."}},
)
async def list_manuals(
    asset_id: AssetIdPath,
    service: ManualServiceDep,
    _user: AnyAuthenticatedUser,
) -> list[ManualRead]:
    """Includes ingestion status, so a client can poll after uploading."""
    manuals = await service.list_for_asset(asset_id)
    return [ManualRead.model_validate(m) for m in manuals]


@router.get(
    "/manuals/{manual_id}",
    response_model=ManualRead,
    status_code=status.HTTP_200_OK,
    summary="Get one manual",
    responses={404: {"description": "No such manual."}},
)
async def get_manual(
    manual_id: ManualIdPath,
    service: ManualServiceDep,
    _user: AnyAuthenticatedUser,
) -> ManualRead:
    """The polling endpoint: watch `status` move pending → ready or failed."""
    manual = await service.get(manual_id)
    return ManualRead.model_validate(manual)


@router.post(
    "/manuals/search",
    response_model=SearchResponse,
    status_code=status.HTTP_200_OK,
    summary="Semantic search over indexed manuals",
    responses={404: {"description": "No such asset."}},
)
async def search_manuals(
    payload: SearchRequest,
    service: ManualServiceDep,
    _user: AnyAuthenticatedUser,
) -> SearchResponse:
    """Find passages by MEANING rather than by keyword.

    "bearing running hot" retrieves a paragraph about excessive shaft
    temperature even though the two share almost no words — that is what the
    embedding buys you over `LIKE '%bearing%'`.

    Any authenticated user may search: reading documentation is the core
    thing a technician needs the system for.

    A POST despite being a read, because the query can be long, can need
    escaping, and — once Phase 6B feeds it to an LLM — should not be sitting
    in every proxy access log between here and the client.
    """
    hits = await service.search(
        payload.query,
        asset_id=payload.asset_id,
        limit=payload.limit,
        min_similarity=payload.min_similarity,
    )

    return SearchResponse(
        query=payload.query,
        results=[
            SearchResult(
                chunk_id=hit.chunk_id,
                manual_id=hit.manual_id,
                manual_title=hit.manual_title,
                page_number=hit.page_number,
                content=hit.content,
                similarity=round(hit.similarity, 4),
            )
            for hit in hits
        ],
        total=len(hits),
    )
