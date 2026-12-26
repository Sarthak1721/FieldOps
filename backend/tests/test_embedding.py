"""Unit tests for the embedding layer.

The cosine-similarity tests use hand-written vectors and no model at all —
the maths is the thing under test, and it should be visible as arithmetic
rather than taken on faith from an operator.

The one test that loads the real model is marked `slow`: it downloads ~67MB
on first run and takes seconds thereafter.
"""

import asyncio

import pytest

from app.core.config import get_settings
from app.services.embedding import (
    EmbeddingModel,
    cosine_similarity,
    get_embedding_model,
)

# --- Cosine similarity, from first principles -------------------------------


def test_identical_vectors_have_similarity_one() -> None:
    assert cosine_similarity([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]) == pytest.approx(1.0)


def test_orthogonal_vectors_have_similarity_zero() -> None:
    """No shared direction at all — the definition of unrelated."""
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)


def test_opposite_vectors_have_similarity_minus_one() -> None:
    assert cosine_similarity([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0)


def test_cosine_ignores_magnitude() -> None:
    """WHY COSINE AND NOT EUCLIDEAN DISTANCE.

    These two vectors point identically and differ only in length. For
    embeddings, length largely tracks TEXT LENGTH — so Euclidean distance
    would rank a long passage as less similar than a short one saying the
    same thing. Cosine measures the angle and ignores that entirely.
    """
    assert cosine_similarity([1.0, 1.0], [100.0, 100.0]) == pytest.approx(1.0)


def test_zero_vector_returns_zero_rather_than_dividing_by_zero() -> None:
    """A zero vector has no direction, so similarity is undefined.

    Returning 0.0 beats raising: an empty or degenerate chunk should rank
    last, not crash the search.
    """
    assert cosine_similarity([0.0, 0.0], [1.0, 1.0]) == 0.0


def test_mismatched_dimensions_are_rejected() -> None:
    """Vectors from different models are not comparable.

    Not "less accurate" — meaningless. They describe positions in different
    spaces. Failing loudly is the only correct behaviour.
    """
    with pytest.raises(ValueError, match="same number of dimensions"):
        cosine_similarity([1.0, 2.0], [1.0, 2.0, 3.0])


# --- The real model ---------------------------------------------------------


@pytest.mark.slow
def test_model_dimensions_match_the_configured_value() -> None:
    """THE CONFIGURATION GUARD.

    EMBEDDING_DIMENSIONS appears in three places: settings, the vector(N)
    database column, and the model's actual output. If they disagree, every
    insert fails at runtime with a Postgres type error that names none of
    them.

    This test is what makes a model swap fail HERE, with a clear message,
    rather than in production on the first upload.
    """
    model = get_embedding_model()

    vector = model.embed_query("disk space")

    assert len(vector) == get_settings().EMBEDDING_DIMENSIONS


@pytest.mark.slow
def test_related_text_scores_higher_than_unrelated_text() -> None:
    """THE PROPERTY THE WHOLE PHASE DEPENDS ON.

    Semantic search only works if meaning maps to proximity. These two
    phrases share almost no words, so keyword search would rank them as
    unrelated — the embedding should not.

    Asserting the ORDERING rather than an absolute score: exact values shift
    between model versions, but the relationship must hold or retrieval is
    worthless.
    """
    model = get_embedding_model()

    query = model.embed_query("the disk is almost full")
    related, unrelated = model.embed_documents(
        ["no storage space left on the volume", "quarterly invoice payment terms"]
    )

    assert cosine_similarity(query, related) > cosine_similarity(query, unrelated)


@pytest.mark.slow
def test_embedding_is_deterministic() -> None:
    """The same text must always produce the same vector.

    If it did not, re-indexing a document would move it in vector space and
    search results would drift for no reason.
    """
    model = get_embedding_model()

    assert model.embed_query("disk") == model.embed_query("disk")


@pytest.mark.slow
def test_batching_returns_one_vector_per_input_in_order() -> None:
    """Order matters enormously: the pipeline zips these back against their
    chunks. A reordering would attach every vector to the wrong text —
    silently, with no error, and every search result subtly wrong."""
    model = get_embedding_model()

    vectors = model.embed_documents(["alpha", "beta", "gamma"])

    assert len(vectors) == 3
    assert vectors[0] == model.embed_documents(["alpha"])[0]
    assert vectors[2] == model.embed_documents(["gamma"])[0]


# --- Around the model -------------------------------------------------------


class Recorder:
    """Stands in for the model itself and notes what it is given."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.texts += texts
        return [[0.0] * get_settings().EMBEDDING_DIMENSIONS for _ in texts]


async def test_only_a_question_gets_the_instruction() -> None:
    """The model is told that a text is a question. In front of a guide, the
    same words would only make all guides look more alike."""
    settings = get_settings().model_copy(update={"EMBEDDING_QUERY_PREFIX": "Find: "})
    model = EmbeddingModel(settings)
    model._model = recorder = Recorder()

    model.embed_query("why is it slow?")
    await model.aembed_query("why is it down?")
    model.embed_documents(["It is slow."])
    await model.aembed_documents(["It is down."])

    assert recorder.texts == [
        "Find: why is it slow?",
        "Find: why is it down?",
        "It is slow.",
        "It is down.",
    ]


async def test_async_embedding_runs_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE REGRESSION TEST FOR THE WORST BUG IN THIS PROJECT.

    embed_documents is synchronous CPU-bound inference. Awaiting it directly
    inside an async task does not make it concurrent — it seizes the event
    loop thread and the whole process stops serving requests. Measured on a
    60-page upload, /health went from 10ms to 13,118ms, which a Kubernetes
    livenessProbe would read as a dead pod and restart mid-ingestion.

    Asserting this with a stopwatch would be flaky, so we assert the
    MECHANISM: asyncio.to_thread was used. Delete that call and this test
    fails, with no timing involved.

    Same technique as the login timing defence — when the property you care
    about is hard to observe directly, test the mechanism that produces it.
    """
    calls: list[object] = []
    real_to_thread = asyncio.to_thread

    async def spy(func, /, *args, **kwargs):
        calls.append(func)
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", spy)

    model = EmbeddingModel(get_settings())
    model._model = Recorder()
    await model.aembed_documents(["It is slow."])
    await model.aembed_query("why is it slow?")

    # `==`, not `is`. Every attribute access on a bound method builds a NEW
    # method object, so `model.f is model.f` is False. Equality compares the
    # underlying function and the instance, which is what we actually mean.
    assert calls == [model.embed_documents, model.embed_query], (
        "Something is embedded without asyncio.to_thread. Synchronous "
        "inference on the event loop freezes every request in the process."
    )


def test_empty_batch_returns_empty_without_loading_the_model() -> None:
    """A guide with no extractable text must not pay to load a model.

    Not marked slow, because it must not touch the model at all.
    """
    model = EmbeddingModel(get_settings())

    assert model.embed_documents([]) == []
    assert model._model is None, "the model was loaded for an empty batch"
