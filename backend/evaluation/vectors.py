"""Prints the vectors of every text that the evaluation could use. TEMPORARY.

The settings of the search are chosen by trying many of them, and the model
that makes the vectors cannot be downloaded everywhere. With this output they
can be tried without it. Goes away again once the settings are chosen.
"""

import asyncio
import base64
import hashlib
import re

import numpy

from app.core.config import get_settings
from app.services.chunking import split_markdown, split_text
from app.services.embedding import EmbeddingModel
from app.services.search_text import piece_name, spell_out
from evaluation.questions import ANSWERED, NOT_COVERED
from evaluation.run import SAMPLE_GUIDES

#: What the authors of the model suggest to put in front of a question.
#: https://huggingface.co/BAAI/bge-small-en-v1.5
INSTRUCTION = "Represent this sentence for searching relevant passages: "

DEMO_QUESTIONS = [
    "Checkout returns 502 for every order: what should I do?",
    "Disk is 85% full and still growing: what should I do?",
    "The email worker keeps restarting: what should I do?",
    "Why would checkout return 502 after a deploy?",
    "Why does checkout return 502 after a deploy?",
    "my pod keeps crashing",
    "How do I find out why a pod keeps restarting?",
    "The disk of the orders database is almost full",
    "KubePodCrashLooping",
    "etcdBackendQuotaLowSpace",
]


def joined(title: str, text: str) -> list[str]:
    """Neighbouring sections in one piece, for as long as they fit."""
    pieces: list[str] = []
    for chunk in split_markdown(text, title=title, chunk_size=1000):
        part = f"{chunk.section}\n{chunk.content}" if chunk.section else chunk.content
        if pieces and len(pieces[-1]) + len(part) < 1000:
            pieces[-1] += f"\n\n{part}"
        else:
            pieces.append(part)
    return pieces


def texts() -> list[str]:
    """Each one once, in an order that is the same everywhere."""
    found: dict[str, None] = {}
    for path in sorted(SAMPLE_GUIDES.glob("*/*.md")):
        title, text = path.stem, path.read_text(encoding="utf-8")
        for chunk in split_markdown(text, title=title, chunk_size=1000):
            name = spell_out(piece_name(title, chunk.section))
            found[f"{name}\n\n{chunk.content}"] = None
            found[f"{name}\n\n{spell_out(chunk.content)}"] = None
        body = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.DOTALL)
        for chunk in split_text(body, chunk_size=1000, overlap=150):
            found[chunk.content] = None
            found[f"{spell_out(title)}\n\n{chunk.content}"] = None
        for piece in joined(title, text):
            found[f"{spell_out(title)}\n\n{piece}"] = None

    for question in [*ANSWERED, *NOT_COVERED, *DEMO_QUESTIONS]:
        found[question] = None
        found[spell_out(question)] = None
        found[INSTRUCTION + spell_out(question)] = None
    return list(found)


async def main() -> None:
    everything = texts()
    checksum = hashlib.sha256("\0".join(everything).encode()).hexdigest()
    vectors = await EmbeddingModel(get_settings()).aembed_documents(everything)
    packed = base64.b64encode(numpy.array(vectors, dtype="<f2").tobytes()).decode()

    print(f"VECTORS {len(everything)} {checksum}")
    for start in range(0, len(packed), 4000):
        print(f"V {packed[start : start + 4000]}")
    print("VECTORS END")


if __name__ == "__main__":
    asyncio.run(main())
