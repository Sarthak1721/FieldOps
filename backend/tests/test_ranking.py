"""Merging the two rankings. Arithmetic, so no database and no model."""

from app.repositories.guide import SearchHit
from app.services.ranking import merge_rankings


def ranking(*chunk_ids: int, similarity: float = 0.7) -> list[SearchHit]:
    return [
        SearchHit(
            chunk_id=chunk_id,
            guide_id=1,
            guide_title="Guide",
            page_number=None,
            section=None,
            content="Text.",
            similarity=similarity,
        )
        for chunk_id in chunk_ids
    ]


def ids(hits: list[SearchHit]) -> list[int]:
    return [hit.chunk_id for hit in hits]


def test_a_chunk_found_by_both_searches_beats_one_found_by_either() -> None:
    assert ids(merge_rankings(ranking(1, 2), ranking(3, 2))) == [2, 1, 3]


def test_first_place_in_one_search_beats_last_place_in_both() -> None:
    """Thirty hits each, as in the app. A chunk that both searches barely found
    is not better than one that a search puts first and the other misses."""
    first = ranking(1, *range(100, 128), 2)
    second = ranking(*range(200, 229), 2)

    merged = ids(merge_rankings(first, second))

    assert merged.index(1) < merged.index(2)


def test_nothing_that_either_search_found_is_lost_or_repeated() -> None:
    merged = merge_rankings(ranking(1, 2, 3), ranking(3, 4))

    assert sorted(ids(merged)) == [1, 2, 3, 4]


def test_one_ranking_alone_keeps_its_order() -> None:
    """The search by words finds nothing when the question shares no word with
    any guide, and that must not change what the other one says."""
    assert ids(merge_rankings(ranking(5, 3, 9), [])) == [5, 3, 9]


def test_only_positions_count_not_scores() -> None:
    """The two kinds of score are on different scales, so a high one from one
    search must not outweigh being found by both."""
    first = ranking(1, similarity=0.99) + ranking(2, similarity=0.3)

    assert ids(merge_rankings(first, ranking(2, similarity=0.3))) == [2, 1]
