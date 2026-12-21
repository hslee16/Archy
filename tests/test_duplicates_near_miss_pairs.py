"""Near-miss clustering on hand-made token bags: the floor, the budget and the group."""

from __future__ import annotations

from collections import Counter

import pytest

from archy.duplicates import (
    _Candidate,
    _cluster_by_similarity,
    _near_miss_group,
)
from tests.duplicates_helpers import make_fn


def _cand(qual: str, size: int, bag: dict[str, int]):

    return _Candidate(
        qual, f"{qual}.py", make_fn(qual, shape=f"s-{qual}", size=size, line=1), Counter(bag)
    )


def test_a_pair_exactly_at_the_floor_joins_when_its_size_is_exactly_the_band_limit():
    """Jaccard 10/20 is 0.5, and size 20 is exactly size 10 / 0.5: both edges are inclusive."""

    items = [_cand("a", 10, {"x": 10}), _cand("b", 20, {"x": 10, "y": 10})]

    components, weights, truncated = _cluster_by_similarity(items, 0.5, 100)

    assert not truncated
    assert sorted(len(c) for c in components.values()) == [2]
    assert list(weights.values()) == [0.5]


def test_the_comparison_budget_stops_at_exactly_max_comparisons_and_warns():

    same = {"x": 10}
    items = [_cand("a", 10, same), _cand("b", 10, same), _cand("c", 10, same)]

    with pytest.warns(UserWarning, match="token-comparison budget"):
        _components, weights, truncated = _cluster_by_similarity(items, 0.5, 1)

    assert truncated
    assert len(weights) == 1  # a-b was compared; a-c and b-c were not


def test_a_near_miss_group_reports_its_weakest_edge_and_its_median_size():

    items = [_cand("a", 10, {"x": 1}), _cand("b", 12, {"x": 1}), _cand("c", 14, {"x": 1})]
    edges = {frozenset({0, 1}): 0.9, frozenset({1, 2}): 0.6}

    group = _near_miss_group(items, [0, 1, 2], edges, 0.5)

    assert group.similarity == 0.6
    assert group.size == 12
    assert group.member_count == 3
    assert group.redundancy == 12 * 2


def test_a_two_member_near_miss_group_ranks_by_its_larger_member():
    """With two members the median index is 1, so the group is as big as the larger one."""
    items = [_cand("a", 10, {"x": 1}), _cand("b", 14, {"x": 1})]

    group = _near_miss_group(items, [0, 1], {frozenset({0, 1}): 0.9}, 0.5)

    assert group.size == 14
    assert group.redundancy == 14
