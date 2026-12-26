"""Splitting document text into embeddable chunks.

WHY CHUNK AT ALL

An embedding is a fixed-size vector no matter how much text you feed it. Give
it a whole 200-page guide and you get 384 numbers describing "a document
about databases, generally" — which is close to every question and useful for
none. Averaging destroys the specifics you are searching for.

Chunks are small enough that one vector genuinely describes one idea.

WHY OVERLAP

Split at a fixed length and you will eventually cut mid-sentence:

    ...never restart the primary database until | the replica has caught up...

Neither half contains the whole fact. A question about restarting it matches
neither chunk well, and the answer — which IS in the guide — is unfindable.
Overlapping consecutive chunks means every sentence appears whole in at least
one of them.

TWO WAYS TO CUT, because there are two kinds of guide

    PDF        a stream of text with page breaks and nothing else to go on.
               Cut by length, with overlap: split_pages.
    Markdown   already divided into sections by the person who wrote it, who
               knew where one thought ends and the next begins. Cut there, and
               no overlap is needed: split_markdown.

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
    #: Where to find it again. A PDF has pages; Markdown has sections, as in
    #: "Mitigation › Defrag". A citation needs one of the two.
    page_number: int | None = None
    section: str | None = None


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
    "see page 42" instead of "it says somewhere in this guide". For an
    engineer in the middle of an outage, that is the difference between a
    useful answer and a research project.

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


# --- Markdown ---------------------------------------------------------------

#: The block of settings some tools put at the very top of a file.
_FRONT_MATTER = re.compile(r"\A---\n.*?\n---(?:\n|\Z)", re.DOTALL)

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.*)$")

#: The folding tags GitHub understands. ONLY THESE, by name. Removing every
#: <tag> would also remove <namespace> from `kubectl -n <namespace> get pods`,
#: and what is left is a different command.
_FOLDING = re.compile(r"</?(?:details|summary)>|<br ?/?>", re.IGNORECASE)

#: How much longer than a normal chunk a block of commands may be before it is
#: cut after all. A script nobody can run half of is worth one long chunk; a
#: thousand lines of YAML are not.
_CODE_ALLOWANCE = 4

#: "To resize the volume, run:" is an announcement. Half a page that happens to
#: end in a colon is not.
_LONGEST_ANNOUNCEMENT = 300


def split_markdown(text: str, *, title: str, chunk_size: int) -> list[Chunk]:
    """Cut a Markdown guide at its headings.

    ONE SECTION, ONE CHUNK, unless a section is longer than `chunk_size`. Then
    it is cut between paragraphs, and a block of commands stays in one piece:
    half a command is not half as useful, it is dangerous.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")

    chunks: list[Chunk] = []
    for section, body in named_sections(text, title=title):
        for piece in _pack(_blocks(body), chunk_size):
            chunks.append(Chunk(index=len(chunks), content=piece, section=section))

    return chunks


def named_sections(text: str, *, title: str) -> list[tuple[str | None, str]]:
    """The sections of a Markdown guide, each as its name and its text.

    `title` is only used to recognise a first heading that repeats it, so that
    a section is called "Diagnosis" and not "KubePodCrashLooping › Diagnosis"
    under a title that already says KubePodCrashLooping.
    """
    named: list[tuple[str | None, str]] = []
    for path, body in _sections(text):
        if path and _same_name(path[0], title):
            path = path[1:]
        named.append((" › ".join(path)[:300] or None, body))
    return named


def _same_name(a: str, b: str) -> bool:
    """"CPU Throttling High" and "CPUThrottlingHigh" are the same title."""

    def bare(name: str) -> str:
        return re.sub(r"[\W_]+", "", name).lower()

    return bare(a) == bare(b)


def _sections(text: str) -> list[tuple[list[str], str]]:
    """Every heading path with the text directly below it, in reading order.

    Headings with nothing below them are left out. They are common in
    unfinished guides, and a chunk that says only "Diagnosis" would match any
    question about diagnosing anything.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = _FRONT_MATTER.sub("", text.lstrip("\ufeff")).split("\n")

    sections: list[tuple[list[str], str]] = []
    path: list[tuple[int, str]] = []
    body: list[str] = []

    def close() -> None:
        joined = "\n".join(body).strip("\n")
        if joined.strip():
            sections.append(([name for _, name in path], joined))
        body.clear()

    for line, is_code in zip(lines, _code_lines(lines), strict=True):
        # "# install the tools" is a heading in a guide and a comment in a
        # shell script. Only the fence around it tells which.
        heading = None if is_code else _HEADING.match(line)
        if heading is None:
            body.append((line if is_code else _FOLDING.sub("", line)).rstrip())
            continue

        close()
        level = len(heading.group(1))
        path = [item for item in path if item[0] < level]
        path.append((level, _heading_text(heading.group(2))))

    close()
    return sections


def _heading_text(raw: str) -> str:
    """The words of a heading, without the marks people put around them."""
    name = raw.strip()
    # "## Diagnosis ##" is allowed too. "## Written in C#" ends in a letter.
    without_end = name.rstrip("#")
    if not without_end or without_end[-1] in " \t":
        name = without_end.rstrip()
    if len(name) > 4 and name.startswith("**") and name.endswith("**"):
        name = name[2:-2].strip()
    return name


def _fence(line: str) -> tuple[str, str] | None:
    """The ``` or ~~~ a line starts with, and whatever follows it."""
    text = line.strip()
    for mark in ("`", "~"):
        if text.startswith(mark * 3):
            rest = text.lstrip(mark)
            if mark in rest:
                return None   # ```like this``` is a few words, not a block
            return text[: len(text) - len(rest)], rest
    return None


def _code_lines(lines: list[str]) -> list[bool]:
    """Which lines belong to a ``` block, including the fences themselves.

    A block ends with the same character, at least as many of them, and
    nothing after it. That is what lets a guide about Markdown show ``` inside
    a block that was opened with ````.

    A FENCE THAT IS NEVER CLOSED DOES NOT COUNT. By the letter of the standard
    it runs to the end of the file, so one forgotten line would turn every
    section after it into "code" and their headings would be lost. One of the
    first hundred real guides we loaded had exactly that.
    """
    is_code = [False] * len(lines)
    never_closed: tuple[str, ...] = ()
    start = 0

    while start < len(lines):
        opening = _fence(lines[start])
        end = None
        # What could not be closed before cannot be closed further down either.
        # Without this check, a file full of open fences would be read to its
        # end once for every line in it.
        if opening and not opening[0].startswith(never_closed):
            end = _closing_fence(lines, start + 1, opening[0])
            if end is None:
                never_closed += (opening[0],)

        if end is None:
            start += 1
            continue
        is_code[start : end + 1] = [True] * (end + 1 - start)
        start = end + 1

    return is_code


def _closing_fence(lines: list[str], start: int, fence: str) -> int | None:
    for number in range(start, len(lines)):
        found = _fence(lines[number])
        if found and found[0].startswith(fence) and not found[1]:
            return number
    return None


def _blocks(body: str) -> list[tuple[str, bool]]:
    """Paragraphs and blocks of commands, with whether each contains code."""
    lines = body.split("\n")
    blocks: list[tuple[str, bool]] = []
    current: list[str] = []
    in_code = False

    for line, is_code in zip(lines, _code_lines(lines), strict=True):
        is_blank = not is_code and not line.strip()
        if current and (is_blank or is_code != in_code):
            blocks.append(("\n".join(current), in_code))
            current = []
        if not is_blank:
            current.append(line)
            in_code = is_code
    if current:
        blocks.append(("\n".join(current), in_code))

    # "To resize the volume, run:" and the command after it are worth little
    # apart, so whatever is announced with a colon stays with it.
    joined: list[tuple[str, bool]] = []
    for text, has_code in blocks:
        before = joined[-1][0] if joined else ""
        if before.endswith(":") and len(before) <= _LONGEST_ANNOUNCEMENT:
            joined.pop()
            text = f"{before}\n\n{text}"
        joined.append((text, has_code))
    return joined


def _pack(blocks: list[tuple[str, bool]], chunk_size: int) -> list[str]:
    """Join neighbouring blocks for as long as they fit in one chunk."""
    pieces: list[str] = []
    current = ""

    for text, has_code in blocks:
        joined = f"{current}\n\n{text}" if current else text
        if len(joined) <= chunk_size:
            current = joined
            continue

        if current:
            pieces.append(current)
        *whole, current = _cut_long_block(text, chunk_size, has_code)
        pieces.extend(whole)

    if current:
        pieces.append(current)
    return pieces


def _cut_long_block(block: str, chunk_size: int, has_code: bool) -> list[str]:
    """One endless paragraph, list or script, in pieces. Usually just one."""
    limit = chunk_size * _CODE_ALLOWANCE if has_code else chunk_size
    pieces: list[str] = []
    start = 0

    while len(block) - start > limit:
        if has_code:
            # Never in the middle of a line. A command cut in two is two
            # commands, and neither is the one that was written.
            line_end = block.rfind("\n", start + limit // 2, start + limit)
            cut = line_end + 1 if line_end != -1 else start + limit
        else:
            cut = start + _find_boundary(block[start : start + limit], limit)
        pieces.append(block[start:cut].rstrip())
        start = cut

    return [*pieces, block[start:]]
