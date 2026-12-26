"""Guide ingestion and retrieval."""

import hashlib
import logging
import uuid
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import (
    BusinessRuleError,
    ConflictError,
    NotFoundError,
)
from app.core.text import storable
from app.models.guide import Guide, GuideChunk, GuideStatus
from app.models.user import User
from app.repositories.guide import GuideRepository, SearchHit
from app.repositories.service import ServiceRepository
from app.services.chunking import (
    Chunk,
    named_sections,
    split_markdown,
    split_pages,
)
from app.services.embedding import EmbeddingModel
from app.services.ranking import merge_rankings
from app.services.search_text import both_spellings, piece_name, spell_out

logger = logging.getLogger(__name__)

#: Every PDF begins with these five bytes. Checked instead of trusting the
#: Content-Type header or the file extension, both of which are supplied by
#: the client and therefore worthless as a security control. Renaming
#: malware.exe to guide.pdf changes neither the bytes nor the danger.
PDF_MAGIC = b"%PDF-"

#: Names that say a file is meant to be read as Markdown. Plain text is valid
#: Markdown without any headings.
MARKDOWN_EXTENSIONS = (".md", ".markdown", ".txt")

#: How many chunks each of the two searches hands in before they are merged.
#: More than anybody asks for, so that a chunk which one search puts first and
#: the other twentieth is still known to both.
CANDIDATES = 30


def recognise(filename: str, content: bytes) -> str:
    """".pdf" or ".md". Anything else is refused, with what to do instead.

    THE CONTENT HAS THE LAST WORD, because the name is only something the
    client typed. A PDF gives itself away in its first five bytes. Text has no
    such mark, so there the name says how to read it, and then the content has
    to prove that it really is text.
    """
    if content.startswith(PDF_MAGIC):
        return ".pdf"

    extension = Path(filename).suffix.lower()
    if extension == ".pdf":
        raise BusinessRuleError("File is not a PDF.")
    if extension not in MARKDOWN_EXTENSIONS:
        raise BusinessRuleError("Only PDF and Markdown (.md) files can be uploaded.")

    try:
        # A zero byte is legal UTF-8 and appears in no text, but in nearly
        # every program or picture that was given the wrong name. Postgres
        # could not store it either.
        if "\0" not in content.decode("utf-8"):
            return ".md"
    except UnicodeDecodeError:
        pass
    raise BusinessRuleError(
        "This file is not plain text. If it is, save it as UTF-8 and try again."
    )


class GuideService:
    """Upload, parse, embed, and search guides."""

    def __init__(
        self,
        repository: GuideRepository,
        service_repository: ServiceRepository,
        embedding_model: EmbeddingModel,
        session: AsyncSession,
        settings: Settings,
    ) -> None:
        self._repository = repository
        self._services = service_repository
        self._embeddings = embedding_model
        self._session = session
        self._settings = settings

    # --- Upload -------------------------------------------------------------

    async def upload(
        self,
        service_id: int,
        *,
        filename: str,
        content: bytes,
        title: str | None,
        uploaded_by: User,
    ) -> Guide:
        """Validate and store an uploaded file. Does NOT process it.

        Returns with status PENDING. Parsing and embedding happen separately,
        because a 200-page guide takes tens of seconds to embed and no HTTP
        client should hold a connection open for that. The route returns 202
        ACCEPTED and the client polls.

        VALIDATION ORDER IS DELIBERATE — cheapest and most decisive checks
        first, so a hostile request is rejected before it costs us anything.
        """
        service = await self._services.get_by_id(service_id)
        if service is None:
            raise NotFoundError("Service", service_id)

        # 1. Size. Already enforced by the route while streaming, so this is
        #    defence in depth for any other caller (a CLI importer, a job).
        if len(content) > self._settings.MAX_UPLOAD_BYTES:
            raise BusinessRuleError(
                f"File exceeds the {self._settings.MAX_UPLOAD_BYTES} byte limit."
            )
        if not content:
            raise BusinessRuleError("File is empty.")

        # 2. What it really is.
        extension = recognise(filename, content)

        # 3. Deduplicate BEFORE any expensive work. SHA-256 of the bytes: the
        #    same document uploaded twice is caught here rather than after we
        #    have parsed and embedded it a second time.
        content_hash = hashlib.sha256(content).hexdigest()
        existing = await self._repository.get_by_hash(service_id, content_hash)
        if existing is not None:
            # A FAILED GUIDE IS A RETRY, NOT A DUPLICATE.
            #
            # Failure messages tell people to upload the file again. Doing
            # that used to land here and be refused as already attached, and
            # with no delete endpoint that file was stuck for good.
            if not await self._repository.claim_failed(existing.id):
                raise ConflictError(
                    f"This document is already attached to service '{service.slug}'.",
                    field="file",
                )
            return await self._store_again(
                existing,
                filename=filename,
                content=content,
                title=title,
                uploaded_by=uploaded_by,
            )

        # A UUID we generate, plus a fixed extension. THE CLIENT'S FILENAME
        # NEVER TOUCHES THE PATH. "../../../etc/passwd" and Windows reserved
        # names like CON are both defused by simply not using the input.
        stored_filename = f"{uuid.uuid4().hex}{extension}"
        self._write_file(stored_filename, content)

        guide = Guide(
            service_id=service_id,
            title=title or Path(filename).stem[:300] or "Untitled",
            original_filename=filename[:255],
            stored_filename=stored_filename,
            content_hash=content_hash,
            byte_size=len(content),
            status=GuideStatus.PENDING,
            uploaded_by_id=uploaded_by.id,
        )
        self._repository.add(guide)
        await self._session.commit()
        await self._session.refresh(guide)

        logger.info(
            "Stored guide id=%s service=%s bytes=%s",
            guide.id,
            service.slug,
            len(content),
        )
        return guide

    async def _store_again(
        self,
        guide: Guide,
        *,
        filename: str,
        content: bytes,
        title: str | None,
        uploaded_by: User,
    ) -> Guide:
        """Reuse a failed guide's row for a second attempt.

        The file is written again even though its hash matches: the stored
        copy may be the thing that went missing. A FAILED guide has no chunks
        to clear, because process() commits them together with READY.
        """
        self._write_file(guide.stored_filename, content)

        guide.title = title or guide.title
        guide.original_filename = filename[:255]
        guide.uploaded_by_id = uploaded_by.id
        await self._session.commit()
        await self._session.refresh(guide)

        logger.info("Retrying failed guide id=%s", guide.id)
        return guide

    def _write_file(self, stored_filename: str, content: bytes) -> None:
        destination = Path(self._settings.UPLOAD_DIR)
        destination.mkdir(parents=True, exist_ok=True)
        (destination / stored_filename).write_bytes(content)

    # --- Processing ---------------------------------------------------------

    async def claim_next(self) -> int | None:
        """Take the oldest queued guide, or None if nothing is waiting.

        Committed straight away, so the uploader sees "Indexing" while the
        slow part runs and no transaction stays open behind it.
        """
        guide_id = await self._repository.claim_next()
        await self._session.commit()
        return guide_id

    async def process(self, guide_id: int) -> Guide:
        """Read, cut, embed and store. Runs in the worker, see app/worker.py.

        THE WHOLE FAILURE SURFACE IS CAUGHT AND RECORDED. A background job
        that dies silently leaves a row at PROCESSING forever, and the user has
        no idea whether it is slow or broken. Storing the error means the API
        can say "this PDF is scanned images with no text layer" — which is by
        far the most common real failure, and completely invisible otherwise.
        """
        guide = await self._repository.get_by_id(guide_id)
        if guide is None:
            raise NotFoundError("Guide", guide_id)

        guide.status = GuideStatus.PROCESSING
        await self._session.commit()

        try:
            chunks, page_count = self._cut(guide)
            names = [piece_name(guide.title, chunk.section) for chunk in chunks]

            # ONE batched call, not one per chunk. Model inference has a large
            # fixed cost per invocation and a small marginal cost per item.
            # aembed_documents, NOT embed_documents. The synchronous call
            # would seize the event loop for the whole batch, and even the
            # worker needs its loop: a request to stop arrives there.
            vectors = await self._embeddings.aembed_documents(
                [
                    f"{spell_out(name)}\n\n{chunk.content}"
                    for name, chunk in zip(names, chunks, strict=True)
                ]
            )

            self._repository.add_chunks(
                [
                    GuideChunk(
                        guide_id=guide.id,
                        service_id=guide.service_id,
                        chunk_index=chunk.index,
                        page_number=chunk.page_number,
                        section=chunk.section,
                        content=chunk.content,
                        heading=both_spellings(name),
                        embedding=vector,
                    )
                    for name, chunk, vector in zip(
                        names, chunks, vectors, strict=True
                    )
                ]
            )

            guide.page_count = page_count
            guide.status = GuideStatus.READY
            guide.error_message = None
            await self._session.commit()

            logger.info(
                "Processed guide id=%s pages=%s chunks=%s",
                guide.id,
                page_count,
                len(chunks),
            )

        except Exception as exc:  # noqa: BLE001 - recorded, then re-raised
            # Roll back the partial write FIRST. Without this, the failed
            # transaction is poisoned and the status update below would fail
            # too — leaving the row stuck at PROCESSING, which is the exact
            # state this handler exists to prevent.
            await self._session.rollback()

            guide = await self._repository.get_by_id(guide_id)
            if guide is not None:
                guide.status = GuideStatus.FAILED
                guide.error_message = str(exc)[:1000]
                await self._session.commit()

            logger.exception("Failed to process guide id=%s", guide_id)
            raise

        return guide

    def _cut(self, guide: Guide) -> tuple[list[Chunk], int | None]:
        """The stored file in searchable pieces, and its pages if it has any."""
        path = self._stored_file(guide)

        if not guide.is_pdf:
            chunks = split_markdown(
                path.read_text(encoding="utf-8"),
                title=guide.title,
                chunk_size=self._settings.CHUNK_SIZE,
            )
            if not chunks:
                raise BusinessRuleError("There is no text in this file.")
            return chunks, None

        pages = self._extract_pages(path)
        chunks = split_pages(
            pages,
            chunk_size=self._settings.CHUNK_SIZE,
            overlap=self._settings.CHUNK_OVERLAP,
        )
        if not chunks:
            raise BusinessRuleError(
                "No extractable text. This is usually a scanned PDF with "
                "no text layer, which needs OCR before it can be indexed."
            )
        return chunks, len(pages)

    def _stored_file(self, guide: Guide) -> Path:
        path = Path(self._settings.UPLOAD_DIR) / guide.stored_filename
        if not path.exists():
            raise BusinessRuleError("Stored file is missing.")
        return path

    @staticmethod
    def _extract_pages(path: Path) -> list[str]:
        """Pull text out of a PDF, one string per page.

        Page by page rather than as one blob, so every chunk can carry a page
        number. "See page 42" is the difference between an answer an engineer
        can verify and one they have to take on faith.
        """
        try:
            reader = PdfReader(str(path))
            # A PDF says which letter each of its shapes stands for, and some
            # say it wrong. One such letter in a 200-page guide was enough to
            # fail all of it, hence storable().
            #
            # `or ""` because extract_text() returns None for pages with no
            # text layer — an image-only page in an otherwise fine document.
            # Without it, one scanned page raises TypeError and loses the
            # whole guide.
            return [storable(page.extract_text() or "") for page in reader.pages]
        except PdfReadError as exc:
            raise BusinessRuleError(f"Could not read the PDF: {exc}") from exc

    # --- Retrieval ----------------------------------------------------------

    async def search(
        self,
        query: str,
        *,
        service_id: int | None = None,
        limit: int = 5,
        min_similarity: float | None = None,
    ) -> list[SearchHit]:
        """The pieces of the guides that fit a question, best first.

        SEARCHED TWICE, because neither way finds everything. Of the 85
        questions in evaluation/, 55 have a right guide among the best five
        both ways. The rest:

            14 only by meaning  "NTP stopped working on a host". The guide is
                                about clocks and never mentions NTP.
             4 only by words    "One of our alert rules has a broken
                                expression". The model prefers other guides.
            12 not at all

        THE QUESTION GOES THROUGH THE SAME STEPS AS THE GUIDES. The same model:
        vectors from different models occupy different spaces, and the distance
        between them is meaningless rather than merely inaccurate. And the same
        spelling out of names, or KubePodCrashLooping in a question would not
        look like the guide of that name.

        `min_similarity` exists because a nearest-neighbour search ALWAYS
        returns neighbours. Ask a database guide about tax law and you get the
        five least-irrelevant paragraphs, with no signal that they are
        useless. A floor turns that into an honest empty result, which matters
        most when an LLM is about to use them as its entire evidence. Unless
        told otherwise, it is RAG_MIN_SIMILARITY.

        IT APPLIES TO BOTH SEARCHES. A question about tax law shares words like
        "how" and "limit" with any guide, so having found a word is no proof of
        being relevant. The search by words may change the order. It may never
        let something in.
        """
        if service_id is not None:
            service = await self._services.get_by_id(service_id)
            if service is None:
                raise NotFoundError("Service", service_id)

        # Program output that somebody pasted can contain zero bytes. They mean
        # nothing in a question, and Postgres refuses any text that has one.
        query = query.replace("\0", " ")

        vector = await self._embeddings.aembed_query(spell_out(query))
        by_meaning = await self._repository.search_by_meaning(
            vector, service_id=service_id, limit=CANDIDATES
        )
        by_words = await self._repository.search_by_words(
            both_spellings(query), vector, service_id=service_id, limit=CANDIDATES
        )

        if min_similarity is None:
            min_similarity = self._settings.RAG_MIN_SIMILARITY
        hits = merge_rankings(by_meaning, by_words)
        return [hit for hit in hits if hit.similarity >= min_similarity][:limit]

    async def find_evidence(
        self,
        question: str,
        *,
        service_id: int | None = None,
        max_guides: int,
        min_similarity: float,
    ) -> list[SearchHit]:
        """What an answer should be built from: the best guides, best first.

        FIND WITH SMALL PIECES, ANSWER WITH THE WHOLE GUIDE. A small piece is
        found precisely, but it is rarely the entire answer. "Checkout returns
        502, what do I do?" matches the section that describes the problem, and
        the fix is in the section below it. So a short guide comes back
        complete and in reading order. Of a long one, only the best pieces.

        COUNTED IN GUIDES, NOT IN PIECES. A short guide is four or five pieces
        that all carry its name and all look alike to a search. The five best
        pieces are often one guide, five times, and if that is the wrong guide
        then there is no second chance.

        Empty if nothing reaches `min_similarity`. What the rest of a guide
        says never makes up for a question that matched none of it.
        """
        hits = await self.search(
            question,
            service_id=service_id,
            limit=2 * CANDIDATES,   # all of them
            min_similarity=min_similarity,
        )
        if not hits:
            return []

        found: dict[int, list[SearchHit]] = {}
        for hit in hits:
            if hit.guide_id in found or len(found) < max_guides:
                found.setdefault(hit.guide_id, []).append(hit)

        whole: dict[int, list[SearchHit]] = {}
        for piece in await self._repository.whole_guides(
            found, max_chars=self._settings.RAG_WHOLE_GUIDE_CHARS
        ):
            whole.setdefault(piece.guide_id, []).append(piece)

        evidence: list[SearchHit] = []
        for guide_id, best in found.items():
            # A piece that was found by itself keeps its similarity.
            known = {hit.chunk_id: hit for hit in best}
            pieces = whole.get(guide_id) or best[: self._settings.RAG_CONTEXT_CHUNKS]
            evidence += [known.get(piece.chunk_id, piece) for piece in pieces]
        return evidence

    async def release_connection(self) -> None:
        """Give this request's database connection back to the pool.

        For a caller about to wait on something slow that is not the database.
        A session keeps its connection from its first query until the
        transaction ends, so without this a request waiting ten seconds for an
        LLM also keeps one of the pool's connections busy for ten seconds.

        COMMIT, NOT ROLLBACK, although nothing was written. Both return the
        connection. But rollback also expires every object the session has
        loaded, including the signed-in user, and reading an expired attribute
        needs a query that async code cannot run on attribute access. The
        session stays usable: another query simply takes a new connection.
        """
        await self._session.commit()

    # --- Reading ------------------------------------------------------------

    async def get(self, guide_id: int) -> Guide:
        guide = await self._repository.get_by_id(guide_id)
        if guide is None:
            raise NotFoundError("Guide", guide_id)
        return guide

    async def read(self, guide_id: int) -> list[tuple[str | None, str]]:
        """A Markdown guide from beginning to end, as names and texts.

        FROM THE FILE, and not from the chunks. Those are cut for searching, and
        glued back together they are almost what somebody wrote. Almost is not
        good enough for commands.

        The names are the same as in a search result, so a result can point at
        its place in here.
        """
        guide = await self.get(guide_id)
        if guide.is_pdf:
            raise BusinessRuleError("This guide is a PDF. Open its file instead.")

        text = self._stored_file(guide).read_text(encoding="utf-8")
        return named_sections(text, title=guide.title)

    async def file(self, guide_id: int) -> tuple[Guide, Path]:
        """A guide exactly as it was uploaded."""
        guide = await self.get(guide_id)
        return guide, self._stored_file(guide)

    async def list_for_service(self, service_id: int) -> list[Guide]:
        service = await self._services.get_by_id(service_id)
        if service is None:
            raise NotFoundError("Service", service_id)
        return list(await self._repository.list_for_service(service_id))
