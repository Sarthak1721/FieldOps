"""Turning text into vectors.

WHAT AN EMBEDDING IS

A function from text to a fixed-length list of floats, where SIMILAR MEANING
produces NEARBY vectors. That is the entire trick, and it is why semantic
search works where keyword search fails:

    "the pod keeps restarting"     ─┐
    "container in a crash loop"     ├─ close together in vector space
    "process exits, then comes back"┘   despite sharing almost no words

    "invoice payment terms"       ── far away

Nearness is measured with COSINE SIMILARITY: the cosine of the angle between
two vectors, ignoring their length. 1.0 means identical direction, 0 means
unrelated, -1 means opposite. Angle rather than distance because the LENGTH
of an embedding mostly reflects text length, which is not what we are asking
about.

pgvector's `<=>` operator returns cosine DISTANCE (1 - similarity), so
smaller is better and ORDER BY works naturally.
"""

import asyncio
import logging
import threading
from functools import lru_cache

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

# The model is loaded lazily and guarded by a lock. Two requests arriving
# together during a cold start would otherwise both begin loading it —
# duplicate work, duplicate memory, and on first run two processes racing to
# write the same downloaded files.
_model_lock = threading.Lock()


class EmbeddingModel:
    """Wraps fastembed with a lazily-loaded model.

    WHY LAZY: loading takes seconds and ~100MB of RAM. Doing it at import
    time would mean `pytest --collect-only` loads a neural network, every
    unrelated unit test pays for it, and `alembic upgrade` — which needs no
    model at all — would too.

    Loading on FIRST USE means only the code paths that actually embed pay
    the cost. The trade is that the first search after a restart is slow;
    production warms it during startup, which is a deliberate choice made at
    the entrypoint rather than a side effect of importing a module.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._model = None

    @property
    def dimensions(self) -> int:
        return self._settings.EMBEDDING_DIMENSIONS

    def _ensure_loaded(self):
        if self._model is None:
            with _model_lock:
                # Checked twice on purpose: another thread may have loaded it
                # while we waited for the lock. This is the double-checked
                # locking pattern, and without the second check the lock only
                # serialises the work rather than preventing it.
                if self._model is None:
                    logger.info(
                        "Loading embedding model %s (first use)",
                        self._settings.EMBEDDING_MODEL,
                    )
                    from fastembed import TextEmbedding

                    self._model = TextEmbedding(
                        model_name=self._settings.EMBEDDING_MODEL
                    )
                    logger.info("Embedding model ready")
        return self._model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed many texts at once.

        BATCHING IS NOT AN OPTIMISATION DETAIL. Model inference has a large
        fixed cost per call and a small marginal cost per item, so embedding
        200 chunks one at a time can be an order of magnitude slower than one
        batched call. Any embedding API you use — local or hosted — will have
        the same shape, and hosted ones bill per request too.
        """
        if not texts:
            return []

        model = self._ensure_loaded()
        vectors = [list(map(float, v)) for v in model.embed(texts)]

        # Fail loudly if the model disagrees with the schema. The database
        # column is vector(N) and would reject these anyway, but this error
        # names the actual problem instead of surfacing as a Postgres type
        # error three layers down.
        if vectors and len(vectors[0]) != self.dimensions:
            raise ValueError(
                f"Model {self._settings.EMBEDDING_MODEL} produced "
                f"{len(vectors[0])}-dimensional vectors, but "
                f"EMBEDDING_DIMENSIONS is {self.dimensions}. The database "
                "column has a fixed width; these cannot be stored."
            )
        return vectors

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed off the event loop. USE THIS FROM ANY async CODE.

        THE BUG THIS FIXES WAS THE WORST ONE IN THIS PROJECT.

        embed_documents is SYNCHRONOUS, CPU-bound ONNX inference. Calling it
        inside an `async def` does not make it concurrent — it seizes the
        event loop thread and holds it until every vector is computed. While
        that runs, the process serves NOTHING: no logins, no service reads, no
        other uploads, and no health checks.

        Measured on a 60-page upload, against the liveness probe that
        deliberately touches no I/O:

            /health idle             79ms, 10ms, 11ms
            /health during embed     14ms, 13118ms, 142ms, 50ms, 39ms

        Thirteen seconds. A Kubernetes livenessProbe with a 1-3s timeout and
        failureThreshold 3 would declare the pod dead and restart it
        mid-ingestion — the exact crash-loop the liveness/readiness split in
        Phase 2A was built to prevent. One feature quietly dismantled a
        safeguard built four phases earlier.

        asyncio.to_thread hands the work to a worker thread and awaits it, so
        the event loop stays free. It works here specifically because ONNX
        Runtime releases the GIL during inference — for pure-Python CPU work
        a thread would not help and you would need a process pool.

        THE GENERAL RULE, and it is worth carrying: `async def` does not make
        code concurrent. `await` on genuine I/O yields the loop. A blocking
        CPU call inside async code blocks EVERY request in the process, and
        the symptom appears somewhere else entirely — which is why this
        surfaced as "the status field never shows processing" rather than as
        "embedding is slow".
        """
        return await asyncio.to_thread(self.embed_documents, texts)

    def embed_query(self, text: str) -> list[float]:
        """Embed a single search query.

        NOT THE SAME AS EMBEDDING A DOCUMENT. A question does not look like its
        answer, so many embedding models are ASYMMETRIC: they want to be told
        that a text is a question. This one takes a short instruction in front
        of it, see EMBEDDING_QUERY_PREFIX.

        Easy to forget, because everything works without it and is only a
        little worse. Searching by meaning alone, a right guide is among the
        best three for 63 of the 85 questions in evaluation/ with it, and for
        59 without.
        """
        return self.embed_documents([self._settings.EMBEDDING_QUERY_PREFIX + text])[0]

    async def aembed_query(self, text: str) -> list[float]:
        """Embed one query off the event loop.

        A single short query is ~10ms rather than seconds, so the blocking
        cost is far smaller than for a batch — but 10ms of frozen event loop
        on every search still adds up under load, and consistency is cheaper
        than remembering which of two methods is safe to call where.
        """
        return await asyncio.to_thread(self.embed_query, text)


@lru_cache
def get_embedding_model() -> EmbeddingModel:
    """One model instance per process. Same pattern as get_settings.

    Not a module-level instance, so importing this module stays free.
    """
    return EmbeddingModel(get_settings())


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Cosine similarity, implemented here purely to make it concrete.

    The database does this for us with `<=>`. This exists so the concept is
    visible as arithmetic rather than an opaque operator, and so tests can
    assert on similarity without a database.

        similarity = (a · b) / (|a| * |b|)

    The dot product measures how much the vectors point the same way; the
    magnitudes normalise out length, which is why cosine ignores how long the
    text was.
    """
    if len(a) != len(b):
        raise ValueError("Vectors must have the same number of dimensions")

    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(y * y for y in b) ** 0.5

    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)
