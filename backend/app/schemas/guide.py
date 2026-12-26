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
    is_pdf: bool = Field(description="A PDF is read as a file, Markdown as text.")
    page_count: int | None
    status: GuideStatus
    error_message: str | None
    created_at: datetime


class GuideSection(BaseModel):
    """One section of a Markdown guide."""

    name: str | None = Field(
        description="The same as `section` in a search result. Null for text "
        "above the first heading."
    )
    text: str


class SearchResult(BaseModel):
    """One retrieved passage.

    Every field except `content` exists to make the answer VERIFIABLE. A
    retrieval system that returns text with no provenance is asking to be
    trusted blindly.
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
            "How close the meaning is, as cosine similarity from 0 to 1. The "
            "results are NOT in this order: they are ranked by meaning and by "
            "shared words together."
        )
    )


class SearchResponse(BaseModel):
    """Results plus the query that produced them.

    Echoing the query back matters more than it looks: results are ranked
    by scores the user cannot recompute, so showing what was actually asked is
    the only way they can judge whether a weak result is the corpus's fault or
    the question's.
    """

    query: str
    results: list[SearchResult]
    total: int


class SearchRequest(BaseModel):
    """Body of the search endpoint.

    A POST with a JSON body rather than a GET with a query string: search
    text can be long, can contain characters that need escaping, and is
    something we would rather not see in every proxy access log along the way.
    """

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=3, max_length=1000)
    service_id: int | None = Field(
        default=None, ge=1, description="Restrict to one service's guides."
    )
    limit: int = Field(default=5, ge=1, le=20)
    min_similarity: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Discard weaker matches. A nearest-neighbour search always "
            "returns neighbours, however irrelevant, so a floor is what "
            "turns 'no good answer' into an honest empty result. Leave it "
            "out to use the one that answers are held to."
        ),
    )
