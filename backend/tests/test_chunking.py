"""Unit tests for text chunking — pure functions, no database, no model.

Chunking bugs are SILENT. Nothing crashes; retrieval just quietly gets worse,
and you find out months later when someone says "the search never finds
anything about backups". That makes exhaustive unit tests here worth more than
they look.
"""

import time
from inspect import cleandoc

import pytest

from app.core.config import get_settings
from app.services.chunking import (
    normalise_whitespace,
    split_markdown,
    split_pages,
    split_text,
)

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
    assert normalise_whitespace("connection      refused") == "connection refused"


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
    """CITATIONS. 'See page 42' versus 'somewhere in this guide' is the
    difference between an answer an engineer can verify and a research
    project."""
    chunks = split_pages(["first page", "second page"], chunk_size=100, overlap=10)

    assert [c.page_number for c in chunks] == [1, 2]


def test_page_indices_are_continuous_across_pages() -> None:
    """chunk_index is document-wide, not per page, so it can order the
    whole guide."""
    pages = ["word " * 100, "word " * 100]

    chunks = split_pages(pages, chunk_size=150, overlap=20)

    assert [c.index for c in chunks] == list(range(len(chunks)))


def test_blank_pages_are_skipped_without_breaking_numbering() -> None:
    """An image-only page in an otherwise fine PDF must not shift the page
    numbers of everything after it."""
    chunks = split_pages(["text one", "", "text three"], chunk_size=100, overlap=10)

    assert [c.page_number for c in chunks] == [1, 3]


# --- Markdown ---------------------------------------------------------------


def cut(text: str, *, title: str = "DiskFull", size: int = 1000) -> list[tuple]:
    """(section, content) of every chunk. Lines are dedented for the tests."""
    chunks = split_markdown(cleandoc(text), title=title, chunk_size=size)
    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))
    assert all(chunk.page_number is None for chunk in chunks)
    return [(chunk.section, chunk.content) for chunk in chunks]


def test_markdown_is_cut_at_its_headings() -> None:
    assert cut(
        """
        # DiskFull

        Fires at 90 %.

        ## Meaning
        The disk is nearly full.

        ## Mitigation
        Ask first.
        ### Delete old logs
        They are in /var/log.
        ## Escalate
        Call Platform.
        """
    ) == [
        (None, "Fires at 90 %."),
        ("Meaning", "The disk is nearly full."),
        ("Mitigation", "Ask first."),
        ("Mitigation › Delete old logs", "They are in /var/log."),
        ("Escalate", "Call Platform."),
    ]


@pytest.mark.parametrize("title", ["DiskFull", "Disk Full", "disk-full"])
def test_a_first_heading_that_repeats_the_title_is_dropped(title: str) -> None:
    """The title usually comes from the file name, and the two are rarely
    spelled the same way."""
    assert cut("# DiskFull\n## Impact\nBad.", title=title) == [("Impact", "Bad.")]


def test_a_first_heading_that_says_something_else_is_kept() -> None:
    assert cut("# Orders database\n## Impact\nBad.", title="README") == [
        ("Orders database › Impact", "Bad.")
    ]


def test_a_heading_with_nothing_below_it_is_not_a_chunk() -> None:
    """Unfinished guides are full of them. A chunk that only says "Diagnosis"
    would match every question about diagnosing anything."""
    assert cut("## Diagnosis\n\n## Mitigation\nRestart it.") == [
        ("Mitigation", "Restart it.")
    ]


def test_a_comment_in_a_script_is_not_a_heading() -> None:
    script = """
        ## Mitigation
        ```shell
        # delete everything older than a week
        find /var/log -mtime +7 -delete

        # and restart
        systemctl restart app
        ```
        """
    ((section, content),) = cut(script)

    assert section == "Mitigation"
    assert "# delete everything older than a week" in content
    assert "# and restart" in content


def test_one_forgotten_fence_does_not_swallow_the_rest_of_the_guide() -> None:
    """By the letter of the Markdown standard everything below it is code. This
    came from PrometheusOperatorNodeLookupErrors, one of the first real guides
    that were loaded: its Mitigation section was gone."""
    assert cut("## Diagnosis\n```shell\n$ kubectl get\n\n## Mitigation\nFix.") == [
        ("Diagnosis", "```shell\n$ kubectl get"),
        ("Mitigation", "Fix."),
    ]


def test_a_few_words_in_backticks_do_not_open_a_code_block() -> None:
    """```like this``` at the start of a line. Taken for a fence, it pairs up
    with the next real one, and code and text trade places from there on."""
    assert cut("```df -h``` shows it.\n## Next\n```\n# a comment\n```") == [
        (None, "```df -h``` shows it."),
        ("Next", "```\n# a comment\n```"),
    ]


def test_placeholders_survive_and_folding_tags_do_not() -> None:
    """Both look like HTML. Without <namespace>, the command below would run in
    whichever namespace happens to be selected."""
    text = """
        <details>
        <summary>Full context</summary>
        Run kubectl -n <namespace> delete pod <pod>.<br/>
        </details>
        """
    assert cut(text) == [
        (None, "Full context\nRun kubectl -n <namespace> delete pod <pod>.")
    ]


def test_settings_at_the_top_of_the_file_are_left_out() -> None:
    assert cut("---\ntitle: Disk Full\nweight: 20\n---\n\n# DiskFull\n\nText.") == [
        (None, "Text.")
    ]


def test_files_from_windows_are_read_the_same() -> None:
    """A byte order mark and \\r\\n. Notepad writes both, and either one would
    keep the first heading from being recognised."""
    text = "\ufeff# DiskFull\r\n\r\n## Impact\r\nBad.\r\n"

    chunks = split_markdown(text, title="DiskFull", chunk_size=1000)

    assert [(c.section, c.content) for c in chunks] == [("Impact", "Bad.")]


def test_marks_around_a_heading_are_removed() -> None:
    assert cut("## **Impact** ##\nBad.") == [("Impact", "Bad.")]
    assert cut("## Written in C#\nBad.") == [("Written in C#", "Bad.")]


def test_plain_text_is_one_section_without_a_name() -> None:
    assert cut("Restart it.\n\nThen wait.") == [(None, "Restart it.\n\nThen wait.")]


def test_a_long_section_is_cut_between_paragraphs() -> None:
    text = "## Impact\n" + "a" * 60 + "\n\n" + "b" * 30 + "\n\n" + "c" * 30

    assert cut(text, size=70) == [
        ("Impact", "a" * 60),
        ("Impact", "b" * 30 + "\n\n" + "c" * 30),
    ]


def test_a_long_paragraph_is_cut_between_sentences() -> None:
    """Most people do not wrap their lines, so a paragraph is one long line."""
    text = "The disk is full. " * 20

    pieces = [content for _, content in cut(text, size=100)]

    assert len(pieces) > 1
    assert all(len(piece) <= 100 for piece in pieces)
    assert all(piece.endswith("full.") for piece in pieces)


def test_a_block_of_commands_is_never_cut_in_two() -> None:
    """Even when it is longer than a chunk should be. Half a script does
    something else than the whole one, and nobody can tell from looking."""
    script = "```shell\n" + "kubectl get pods\n\n" * 20 + "```"

    pieces = [content for _, content in cut(f"Look.\n\n{script}\n\nDone.", size=100)]

    assert pieces == ["Look.", script, "Done."]


def test_an_endless_script_is_cut_between_lines() -> None:
    """A thousand lines of YAML are not a command that somebody copies."""
    text = "```\n" + "replicas: 3\n" * 200 + "```"

    pieces = [content for _, content in cut(text, size=100)]

    assert all(len(piece) <= 400 for piece in pieces)
    assert "\n".join(pieces) == text


def test_a_command_stays_with_the_sentence_that_announces_it() -> None:
    """There is room for it in the first chunk, and none for the command."""
    text = "a" * 40 + "\n\nThen resize it:\n\n```\nresize2fs /dev/sda1\n```"

    assert [content for _, content in cut(text, size=70)] == [
        "a" * 40,
        "Then resize it:\n\n```\nresize2fs /dev/sda1\n```",
    ]


@pytest.mark.parametrize(
    "text",
    ["```a\n" * 20_000, "# a" + " " * 100_000 + "b"],
    ids=["fences that are never closed", "one very long heading"],
)
def test_an_odd_file_does_not_keep_the_worker_busy(text: str) -> None:
    """The worker takes one guide at a time, so a file that it cannot get
    through stops the queue for everybody.

    Both of these are 100 KB. Looking for the end of every fence takes two
    minutes, and matching the heading with one regular expression takes days.
    """
    started = time.perf_counter()

    split_markdown(text, title="Odd", chunk_size=1000)

    assert time.perf_counter() - started < 2


def test_markdown_chunk_size_must_be_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        split_markdown("text", title="t", chunk_size=0)
