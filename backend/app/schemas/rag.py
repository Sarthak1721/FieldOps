"""Schemas for the question-answering endpoint."""

from pydantic import BaseModel, ConfigDict, Field


class AskRequest(BaseModel):
    """Body of POST /ask."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        min_length=5,
        max_length=1000,
        description="A question about equipment covered by uploaded manuals.",
        examples=["Why would the bearing temperature be high on this pump?"],
    )
    asset_id: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Restrict to one asset's manuals. Strongly recommended: a "
            "narrower corpus retrieves better context, and better context "
            "is what makes the answer correct."
        ),
    )
    min_similarity: float = Field(
        default=0.6,
        ge=0.0,
        le=1.0,
        description=(
            "Passages below this are discarded. LOWERING THIS IS NOT A WAY "
            "TO GET AN ANSWER — it is a way to get an answer built on "
            "irrelevant context, which is how a confident, well-cited, wrong "
            "answer happens."
        ),
    )


class Citation(BaseModel):
    """One source the answer actually cited.

    THE POINT OF THE WHOLE FEATURE. A generated answer with no traceable
    source is an assertion; with a manual title and page number it is
    something a technician can walk over and verify. In an industrial setting
    that difference is a safety property, not a nicety.
    """

    number: int = Field(description="Matches the [n] marker in the answer.")
    manual_id: int
    manual_title: str
    page_number: int | None
    excerpt: str = Field(description="The passage the answer drew on.")
    similarity: float


class AskResponse(BaseModel):
    """A grounded answer with its evidence."""

    question: str
    answer: str

    grounded: bool = Field(
        description=(
            "False when no manual passage was relevant enough, or the "
            "generated answer cited none, and the system declined to answer. "
            "A client should present that differently from an answer — it is "
            "a refusal, not a result."
        )
    )

    citations: list[Citation] = Field(
        description="Sources the answer actually cited, in order."
    )

    retrieved_count: int = Field(
        description=(
            "How many passages were retrieved, which may exceed the number "
            "cited. Useful for spotting a model that ignored its context."
        )
    )

    usage: dict[str, int] = Field(
        description=(
            "Input and output token counts. Exposed because a feature "
            "billed per token needs its cost visible where it is incurred, "
            "not only in a monthly invoice."
        )
    )

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "question": "Why would bearing temperature be high?",
                    "answer": (
                        "Stop the drive if the bearing housing exceeds 85°C "
                        "under load [1]. The usual cause is inadequate "
                        "lubrication [2]."
                    ),
                    "grounded": True,
                    "citations": [
                        {
                            "number": 1,
                            "manual_id": 3,
                            "manual_title": "Feed Pump Manual",
                            "page_number": 2,
                            "excerpt": "SECTION 3 - THERMAL LIMITS...",
                            "similarity": 0.7266,
                        }
                    ],
                    "retrieved_count": 3,
                    "usage": {"input_tokens": 812, "output_tokens": 64},
                }
            ]
        }
    }
