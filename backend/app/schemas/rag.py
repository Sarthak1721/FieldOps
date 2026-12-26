"""Schemas for the question-answering endpoint."""

from pydantic import BaseModel, ConfigDict, Field


class AskRequest(BaseModel):
    """Body of POST /ask."""

    model_config = ConfigDict(extra="forbid")

    # As short as the title of an incident may be, because that is what the app
    # fills in here when somebody comes from one.
    question: str = Field(
        min_length=3,
        max_length=1000,
        description="A question, or just what is wrong.",
        examples=["Why would checkout return 502 after a deploy?"],
    )
    service_id: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Restrict to one service's guides. Strongly recommended: a "
            "narrower corpus retrieves better context, and better context "
            "is what makes the answer correct."
        ),
    )
    # NO min_similarity HERE, and there used to be one. The floor decides
    # whether the model is called at all, so a client that can lower it can
    # switch off the refusal. It is RAG_MIN_SIMILARITY in the server settings,
    # and extra="forbid" turns an attempt to send it into a 422.


class Citation(BaseModel):
    """One source the answer actually cited.

    THE POINT OF THE WHOLE FEATURE. A generated answer with no traceable
    source is an assertion; with a guide title and a page or section it is
    something an engineer can open and check. Before running a command
    against production, that difference is a safety property, not a nicety.
    """

    number: int = Field(description="Matches the [n] marker in the answer.")
    guide_id: int
    guide_title: str
    page_number: int | None
    section: str | None
    excerpt: str = Field(description="The passage the answer drew on.")
    similarity: float | None = Field(
        description=(
            "How close its meaning is to the question, 0 to 1. Null for a "
            "passage that was not found by itself: it was read because "
            "another part of the same guide matched."
        )
    )


class AskResponse(BaseModel):
    """A grounded answer with its evidence."""

    question: str
    answer: str

    grounded: bool = Field(
        description=(
            "False when no guide passage was relevant enough, or the "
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
            "How many passages the model was given, which may exceed the "
            "number cited. Useful for spotting one that ignored its context."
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
                    "question": "Why does checkout return 502 after a deploy?",
                    "answer": (
                        "The load balancer has no healthy backend [1]. Roll "
                        "back if more than 5% of requests fail for two "
                        "minutes [2]."
                    ),
                    "grounded": True,
                    "citations": [
                        {
                            "number": 1,
                            "guide_id": 3,
                            "guide_title": "Checkout runbook",
                            "page_number": None,
                            "section": "Meaning",
                            "excerpt": "The load balancer has no healthy...",
                            "similarity": 0.7266,
                        }
                    ],
                    "retrieved_count": 3,
                    "usage": {"input_tokens": 812, "output_tokens": 64},
                }
            ]
        }
    }
