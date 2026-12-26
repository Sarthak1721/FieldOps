"""Turning several rankings into one."""

from collections import defaultdict
from collections.abc import Sequence

from app.repositories.guide import SearchHit

#: The larger this is, the less first place is worth compared to tenth, and the
#: more it counts to be found by both searches at all.
#:
#: NOT THE USUAL 60. That number is from the paper that introduced this method
#: (Cormack et al., 2009), where the rankings had a thousand entries. Ours have
#: thirty, and with 60 the LAST place in both of them (2/90) beats the first
#: place in one (1/61). With 5, first in one is worth as much as seventh in both.
#:
#: A right guide is among the best five for 71 of the 85 questions in
#: evaluation/ with 5, and for 66 with 60. Anything from 1 to 10 does about as
#: well as 5.
_RANK_OFFSET = 5


def merge_rankings(*rankings: Sequence[SearchHit]) -> list[SearchHit]:
    """One list from several, best first. RECIPROCAL RANK FUSION.

    A chunk gets 1 / (5 + position) from every list it is in, and the points
    are added up. So being high in one list is good, and being high in both is
    better.

    POSITIONS AND NOT SCORES, because the scores cannot be compared. The search
    by meaning says 0.71 and the search by words says 0.014, on scales that
    have nothing to do with each other. Adding them would need a weight, and
    the right weight would change with every question. Being third in a list
    means the same thing in both.
    """
    points: defaultdict[int, float] = defaultdict(float)
    hits: dict[int, SearchHit] = {}

    for ranking in rankings:
        for position, hit in enumerate(ranking, start=1):
            points[hit.chunk_id] += 1 / (_RANK_OFFSET + position)
            hits.setdefault(hit.chunk_id, hit)

    # sorted() keeps the order of equals, so a tie goes to the first ranking.
    return sorted(hits.values(), key=lambda hit: -points[hit.chunk_id])
