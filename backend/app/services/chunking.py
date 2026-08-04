"""Splitting document text into embeddable chunks.

WHY CHUNK AT ALL

An embedding is a fixed-size vector no matter how much text you feed it. Give
it a whole 200-page manual and you get 384 numbers describing "a document
about pumps, generally" — which is close to every question and useful for
none. Averaging destroys the specifics you are searching for.

Chunks are small enough that one vector genuinely describes one idea.

WHY OVERLAP

Split at a fixed length and you will eventually cut mid-sentence:

    ...bearing temperature above 85°C indicates | inadequate lubrication...

Neither half contains the whole fact. A question about hot bearings matches
neither chunk well, and the answer — which IS in the manual — is unfindable.
Overlapping consecutive chunks means every sentence appears whole in at least
one of them.

Pure functions, no I/O, no database. Trivially unit-testable, which matters
because chunking bugs are silent: nothing crashes, retrieval just quietly
gets worse.
"""

import re
from dataclasses import dataclass

#: Preferred split points, best first. Splitting at a paragraph break keeps a
#: complete thought together; splitting mid-word keeps nothing together.
_BOUNDARY_PATTERNS = [
    "\n\n",   # paragraph
    ".\n",    # end of a line-wrapped sentence
    ". ",     # sentence
    "\n",     # line
    " ",      # word
]


@dataclass(frozen=True)
class Chunk:
    """One piece of a document, ready to embed."""

    index: int
    content: str
    page_number: int | None = None


def normalise_whitespace(text: str) -> str:
    """Collapse the noise PDF extraction leaves behind.

    Extracted PDF text is full of artefacts: hard-wrapped lines mid-sentence,
    runs of spaces from column layout, stray form feeds. Left alone they
    become part of the embedded content and dilute its meaning — the vector
    ends up partly describing the whitespace.

    Deliberately conservative: it preserves paragraph breaks, because those
    are the best split points we have.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\f", "\n\n")
    # 3+ newlines -> exactly 2, preserving the paragraph boundary.
    text = re.sub(r"\n{3,}", "\n\n", text)
    # Runs of spaces/tabs -> one space, without touching newlines.
    text = re.sub(r"[ \t]{2,}", " ", text)
    # Trailing spaces before a newline.
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text.strip()


def _find_boundary(text: str, target: int) -> int:
    """Find the best place to cut at or before `target`.

    Walks the preference list and takes the LAST occurrence of the best
    separator that appears in the back half of the window — "back half" so a
    split point near the start does not produce a tiny chunk.
    """
    window_start = target // 2

    for separator in _BOUNDARY_PATTERNS:
        position = text.rfind(separator, window_start, target)
        if position != -1:
            return position + len(separator)

    # No natural boundary at all (a table, a long identifier). Hard cut
    # rather than emitting an oversized chunk the model would truncate
    # silently — silent truncation is worse than an inelegant split.
    return target


def split_text(
    text: str, *, chunk_size: int, overlap: int
) -> list[Chunk]:
    """Split text into overlapping chunks, preferring natural boundaries.

    `overlap` must be smaller than `chunk_size`, and the check is not
    defensive pedantry: if overlap >= chunk_size, each chunk starts at or
    before the previous one and the loop never terminates. That is an
    infinite loop producing infinite chunks — a hang, then an out-of-memory
    kill, from one bad config value.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if overlap < 0:
        raise ValueError("overlap cannot be negative")
    if overlap >= chunk_size:
        raise ValueError(
            f"overlap ({overlap}) must be smaller than chunk_size "
            f"({chunk_size}), or chunking never terminates"
        )

    cleaned = normalise_whitespace(text)
    if not cleaned:
        return []

    chunks: list[Chunk] = []
    start = 0
    index = 0

    while start < len(cleaned):
        end = start + chunk_size

        if end >= len(cleaned):
            piece = cleaned[start:]
        else:
            boundary = _find_boundary(cleaned[start:end], chunk_size)
            piece = cleaned[start : start + boundary]

        piece = piece.strip()
        if piece:
            chunks.append(Chunk(index=index, content=piece))
            index += 1

        if start + chunk_size >= len(cleaned):
            break

        # Step forward by (what we consumed - overlap), never by less than
        # one character. The max() is the second guard against a
        # non-terminating loop when a boundary lands very early.
        consumed = max(len(piece), 1)
        start += max(consumed - overlap, 1)

    return chunks


def split_pages(
    pages: list[str], *, chunk_size: int, overlap: int
) -> list[Chunk]:
    """Chunk page by page, keeping the page number on every chunk.

    Chunking each page separately rather than concatenating the whole
    document costs a little quality at page boundaries and buys CITATIONS —
    "see page 42" instead of "it says somewhere in this manual". For a
    technician standing in front of a broken pump, that is the difference
    between a useful answer and a research project.

    This is a real trade-off, not a free win: a sentence spanning a page
    break gets split. Traceability wins, because an answer nobody can verify
    is not an answer.
    """
    chunks: list[Chunk] = []
    index = 0

    for page_number, page_text in enumerate(pages, start=1):
        for chunk in split_text(page_text, chunk_size=chunk_size, overlap=overlap):
            chunks.append(
                Chunk(
                    index=index, content=chunk.content, page_number=page_number
                )
            )
            index += 1

    return chunks
