"""Text that comes from outside and has to go into the database."""


def storable(text: str) -> str:
    """The same text without what Postgres cannot take.

    That is a zero byte, and half of a character that needs two halves. Neither
    means anything to a reader, and one of them is enough for the whole row to
    be refused.
    """
    return text.replace("\0", "").encode("utf-8", errors="ignore").decode("utf-8")
