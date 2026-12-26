"""API schemas for guides and retrieval."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.guide import GuideStatus


class GuideRead(BaseModel):
    """One uploaded guide and its ingestion state.

    `stored_filename` and `content_hash` are deliberately absent. They are
    internal: one is a filesystem path component, the other is a
    deduplication key. Neither is any of the client's business, and exposing
    a stored path invites someone to try fetching it directly.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    service_id: int
    title: str
    original_filename: str
    byte_size: int
    page_count: int | None
    status: GuideStatus
    error_message: str | None
    created_at: datetime


class SearchResult(BaseModel):
    """One retrieved passage.

    Every field except `content` exists to make the answer VERIFIABLE. A
    retrieval system that returns text with no provenance is asking to be
    trusted blindly — and in Phase 6B, when an LLM writes prose over these
    passages, the citation is the only thing standing between a useful answer
    and a confident fabrication.
    """

    chunk_id: int
    guide_id: int
    guide_title: str
    page_number: int | None = Field(description="Where it is, in a PDF.")
    section: str | None = Field(
        description="Where it is, in a Markdown guide. Nested headings are "
        "joined, as in 'Mitigation › Defrag'."
    )
    content: str
    similarity: float = Field(
        description=(
            "Cosine similarity, 0 to 1. Above ~0.7 is a strong match; "
            "below ~0.3 is usually noise."
        )
    )


class SearchResponse(BaseModel):
    """Results plus the query that produced them.

    Echoing the query back matters more than it looks: results are ranked
    by a similarity score the user cannot recompute, so showing what was
    actually asked is the only way they can judge whether a weak result is
    the corpus's fault or the question's.
    """

    query: str
    results: list[SearchResult]
    total: int


class SearchRequest(BaseModel):
    """Body of the search endpoint.

    A POST with a JSON body rather than a GET with a query string: search
    text can be long, can contain characters that need escaping, and — once
    Phase 6B arrives — ends up in prompts we would rather not see in every
    proxy access log along the way.
    """

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=3, max_length=1000)
    service_id: int | None = Field(
        default=None, ge=1, description="Restrict to one service's guides."
    )
    limit: int = Field(default=5, ge=1, le=20)
    min_similarity: float = Field(
        default=0.6,
        ge=0.0,
        le=1.0,
        description=(
            "Discard weaker matches. A nearest-neighbour search always "
            "returns neighbours, however irrelevant, so a floor is what "
            "turns 'no good answer' into an honest empty result. "
            "CALIBRATE THIS PER MODEL: 0.6 suits BAAI/bge-small-en-v1.5, "
            "whose cosine space is narrow — unrelated English text still "
            "scores ~0.5 against it. A floor of 0.25 was inert."
        ),
    )
