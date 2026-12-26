"""The question-answering endpoint."""

import logging

from fastapi import APIRouter, status

from app.api.deps import AskingUser, RAGServiceDep
from app.schemas.rag import AskRequest, AskResponse, Citation

logger = logging.getLogger(__name__)

router = APIRouter(tags=["ask"])


@router.post(
    "/ask",
    response_model=AskResponse,
    status_code=status.HTTP_200_OK,
    summary="Ask a question answered from uploaded guides",
    responses={
        422: {"description": "The question could not be processed."},
        429: {"description": "Too many questions. See Retry-After."},
        503: {"description": "The answer service is not configured or is down."},
    },
)
async def ask(
    payload: AskRequest,
    service: RAGServiceDep,
    current_user: AskingUser,
) -> AskResponse:
    """Answer a question using ONLY the indexed guides.

    Any authenticated user may ask, up to a limit per person. Reading the
    documentation is the core thing an engineer needs the system for, and
    this is documentation reading with the searching done for them — but each
    answer is also a paid LLM call.

    A 200 WITH `grounded: false` IS A SUCCESS, NOT AN ERROR. The system
    looked, found nothing relevant enough, and said so. That is the correct
    outcome and a client should render it distinctly — as a refusal, not as
    an answer and not as a failure.
    """
    service.guard_question(payload.question)

    answer = await service.ask(
        payload.question,
        service_id=payload.service_id,
    )

    # Only the sources the model ACTUALLY cited become citations. Returning
    # everything retrieved would imply the answer rests on passages it never
    # used — which is exactly the kind of false provenance that makes a wrong
    # answer more convincing.
    citations = [
        Citation(
            number=number,
            guide_id=hit.guide_id,
            guide_title=hit.guide_title,
            page_number=hit.page_number,
            section=hit.section,
            excerpt=hit.content,
            similarity=None if hit.similarity is None else round(hit.similarity, 4),
        )
        for number, hit in enumerate(answer.sources, start=1)
        if number in answer.cited_indices
    ]

    logger.info(
        "Answered question for user id=%s grounded=%s retrieved=%s cited=%s "
        "tokens_in=%s tokens_out=%s",
        current_user.id,
        answer.grounded,
        len(answer.sources),
        len(citations),
        answer.usage.input_tokens,
        answer.usage.output_tokens,
    )

    return AskResponse(
        question=payload.question,
        answer=answer.text,
        grounded=answer.grounded,
        citations=citations,
        retrieved_count=len(answer.sources),
        usage={
            "input_tokens": answer.usage.input_tokens,
            "output_tokens": answer.usage.output_tokens,
        },
    )
