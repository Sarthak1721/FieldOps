"""Unit tests for text chunking — pure functions, no database, no model.

Chunking bugs are SILENT. Nothing crashes; retrieval just quietly gets worse,
and you find out months later when someone says "the search never finds
anything about lubrication". That makes exhaustive unit tests here worth more
than they look.
"""

import pytest

from app.core.config import get_settings
from app.services.chunking import normalise_whitespace, split_pages, split_text

# --- Whitespace normalisation -----------------------------------------------


def test_paragraph_breaks_survive_normalisation() -> None:
    """Paragraph breaks are the BEST split points we have.

    Collapsing them would leave only sentence and word boundaries, so chunks
    would routinely cut across topic changes.
    """
    assert normalise_whitespace("A\n\n\n\n\nB") == "A\n\nB"


def test_column_layout_spacing_is_collapsed() -> None:
    """PDF column extraction leaves runs of spaces.

    Left alone they get embedded along with the text, so part of the vector
    ends up describing whitespace instead of meaning.
    """
    assert normalise_whitespace("bearing      temperature") == "bearing temperature"


def test_form_feeds_become_paragraph_breaks() -> None:
    """\\f is a page break in extracted PDF text — a real topic boundary."""
    assert normalise_whitespace("page one\fpage two") == "page one\n\npage two"


def test_windows_line_endings_are_normalised() -> None:
    assert normalise_whitespace("a\r\nb") == "a\nb"


# --- Splitting --------------------------------------------------------------


def test_short_text_is_one_chunk() -> None:
    chunks = split_text("Short.", chunk_size=1000, overlap=100)

    assert len(chunks) == 1
    assert chunks[0].content == "Short."


def test_empty_text_produces_no_chunks() -> None:
    """An image-only PDF page extracts to "". It must not become a chunk of
    nothing, which would be embedded and pollute every search."""
    assert split_text("   \n\n  ", chunk_size=100, overlap=10) == []


def test_long_text_is_split_into_several_chunks() -> None:
    chunks = split_text("word " * 500, chunk_size=200, overlap=20)

    assert len(chunks) > 1


def test_chunks_are_indexed_in_order() -> None:
    chunks = split_text("word " * 500, chunk_size=200, overlap=20)

    assert [c.index for c in chunks] == list(range(len(chunks)))


def test_splitting_prefers_paragraph_boundaries() -> None:
    """A chunk that ends mid-thought embeds badly."""
    text = ("A" * 90) + "\n\n" + ("B" * 90)

    chunks = split_text(text, chunk_size=100, overlap=10)

    assert chunks[0].content == "A" * 90


def test_no_chunk_greatly_exceeds_the_target_size() -> None:
    """Oversized chunks get silently TRUNCATED by the model's context window.

    Silent truncation is the worst outcome: the text is stored in full, the
    vector describes only its beginning, and nothing anywhere reports a
    problem.
    """
    chunks = split_text("word " * 800, chunk_size=200, overlap=20)

    for chunk in chunks:
        assert len(chunk.content) <= 220   # target plus boundary slack


def test_consecutive_chunks_overlap() -> None:
    """THE POINT OF OVERLAP.

    Without it a sentence cut across a boundary appears WHOLE in neither
    chunk, so a question about it matches neither — and the answer, which is
    genuinely in the document, is unfindable.
    """
    text = " ".join(f"w{i}" for i in range(400))

    chunks = split_text(text, chunk_size=200, overlap=60)

    first_tail = set(chunks[0].content.split()[-8:])
    second_head = set(chunks[1].content.split()[:20])
    assert first_tail & second_head, "consecutive chunks share no text"


def test_the_whole_document_is_covered() -> None:
    """Nothing may be dropped between chunks.

    A gap is invisible — the search simply never returns the missing passage,
    and you cannot tell that from a search that returns nothing because
    nothing matched.
    """
    text = " ".join(f"w{i}" for i in range(300))

    chunks = split_text(text, chunk_size=150, overlap=30)

    covered = " ".join(c.content for c in chunks)
    for token in ("w0", "w150", "w299"):
        assert token in covered


# --- The guard rails --------------------------------------------------------


def test_overlap_equal_to_chunk_size_is_rejected() -> None:
    """THE INFINITE-LOOP GUARD.

    With overlap >= chunk_size, each chunk starts at or before the previous
    one and the loop never advances: infinite chunks, a hang, then an
    out-of-memory kill — from a single bad config value.

    Failing at the call rather than looping is the difference between a clear
    error and a production incident nobody can diagnose.
    """
    with pytest.raises(ValueError, match="never terminates"):
        split_text("text", chunk_size=100, overlap=100)


def test_overlap_larger_than_chunk_size_is_rejected() -> None:
    with pytest.raises(ValueError, match="never terminates"):
        split_text("text", chunk_size=100, overlap=200)


def test_zero_chunk_size_is_rejected() -> None:
    with pytest.raises(ValueError, match="positive"):
        split_text("text", chunk_size=0, overlap=0)


def test_project_settings_do_not_produce_an_infinite_loop() -> None:
    """Guard the ACTUAL configured values, not just hypothetical bad ones.

    A test that only checks invalid input proves nothing about the numbers
    the application really runs with.
    """
    settings = get_settings()
    chunks = split_text(
        "word " * 2000,
        chunk_size=settings.CHUNK_SIZE,
        overlap=settings.CHUNK_OVERLAP,
    )

    assert len(chunks) > 1


# --- Page-aware splitting ---------------------------------------------------


def test_page_numbers_are_attached_to_every_chunk() -> None:
    """CITATIONS. 'See page 42' versus 'somewhere in this manual' is the
    difference between an answer a technician can verify and a research
    project."""
    chunks = split_pages(["first page", "second page"], chunk_size=100, overlap=10)

    assert [c.page_number for c in chunks] == [1, 2]


def test_page_indices_are_continuous_across_pages() -> None:
    """chunk_index is document-wide, not per page, so it can order the
    whole manual."""
    pages = ["word " * 100, "word " * 100]

    chunks = split_pages(pages, chunk_size=150, overlap=20)

    assert [c.index for c in chunks] == list(range(len(chunks)))


def test_blank_pages_are_skipped_without_breaking_numbering() -> None:
    """An image-only page in an otherwise fine PDF must not shift the page
    numbers of everything after it."""
    chunks = split_pages(["text one", "", "text three"], chunk_size=100, overlap=10)

    assert [c.page_number for c in chunks] == [1, 3]
