"""Near-miss clustering on hand-made token bags: the floor, the budget and the group."""

from __future__ import annotations

from collections import Counter

import pytest

from archy import duplicates
from archy.duplicates import (
    _Candidate,
    _cluster_by_similarity,
    _near_miss_group,
    compute_near_duplicates,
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


# 19 of 21 tokens shared between neighbours (0.905), 18 of 22 between the ends
# (0.818): `a` and `c` are linked only through `b`.
_CHAIN = [{"x": 20}, {"x": 19, "y": 1}, {"x": 18, "y": 2}]


def _chain():
    return [_cand(q, 20, bag) for q, bag in zip("abc", _CHAIN, strict=True)]


def test_a_chained_group_reports_its_two_least_alike_members(monkeypatch):
    """The links alone read 0.905; `a` and `c` are under the 0.85 floor (#1913)."""
    items = _chain()
    assert [duplicates._jaccard(items[i].bag, items[j].bag) for i, j in ((0, 1), (1, 2))] == [
        19 / 21,
        19 / 21,
    ]
    assert duplicates._jaccard(items[0].bag, items[2].bag) == 18 / 22 < 0.85
    monkeypatch.setattr(duplicates, "_near_miss_candidates", lambda sized: items)

    result = compute_near_duplicates([], {}, min_similarity=0.85)

    [group] = result.groups
    assert group.member_count == 3
    assert group.similarity == 18 / 22
    assert not result.truncated


def test_the_groups_share_one_scoring_budget():
    """One unlinked pair in each group and a budget of one: the second is cut."""
    items = _chain() + _chain()
    links = {frozenset(p): 19 / 21 for p in ((0, 1), (1, 2), (3, 4), (4, 5))}

    with pytest.warns(UserWarning, match="similarity may read high"):
        weakest, cut_short = duplicates._weakest_pairs(items, [[0, 1, 2], [3, 4, 5]], links, 1)

    assert cut_short
    assert weakest == [18 / 22, 19 / 21]  # the second never reached its end pair


def test_a_budget_spent_only_on_scoring_marks_the_result_truncated(monkeypatch):
    """Each size is in band with its neighbour alone, so linking takes four
    comparisons and fits; scoring the other six pairs does not."""
    items = [_cand(f"f{n}", n, {"x": n}) for n in (20, 23, 27, 31, 36)]
    monkeypatch.setattr(duplicates, "_near_miss_candidates", lambda sized: items)

    with pytest.warns(UserWarning, match="similarity may read high"):
        result = compute_near_duplicates([], {}, min_similarity=0.85, max_comparisons=4)

    assert [g.member_count for g in result.groups] == [5]
    assert result.truncated


def test_a_link_already_compared_costs_no_budget():
    """Two of the three pairs are links, so a budget of one reaches the third."""
    links = {frozenset((0, 1)): 19 / 21, frozenset((1, 2)): 19 / 21}

    weakest, cut_short = duplicates._weakest_pairs(_chain(), [[0, 1, 2]], links, 1)

    assert not cut_short
    assert weakest == [18 / 22]


def test_scoring_past_the_budget_is_said():
    """Three pairs and a budget of two: the last, lowest one is never reached."""
    with pytest.warns(UserWarning, match="similarity may read high"):
        weakest, cut_short = duplicates._weakest_pairs(_chain(), [[1, 0, 2]], {}, 2)

    assert cut_short
    assert weakest == [19 / 21]


def test_a_later_group_scored_in_full_keeps_the_cut_short_flag():
    """The first group has one unlinked pair and no budget for it; the second is
    fully linked."""
    items = [_cand(q, 10, {"x": 10}) for q in "abcde"]
    linked = {frozenset(p): 0.9 for p in [(0, 1), (1, 2), (3, 4)]}

    with pytest.warns(UserWarning, match="may read high"):
        _, cut_short = duplicates._weakest_pairs(items, [[0, 1, 2], [3, 4]], linked, 0)

    assert cut_short


def test_a_link_weaker_than_the_unlinked_pairs_is_the_group_figure():
    items = [_cand(q, 10, {"x": 10}) for q in "abc"]
    linked = {frozenset((0, 1)): 0.5}

    weakest, _ = duplicates._weakest_pairs(items, [[0, 1, 2]], linked, 10)

    assert weakest == [0.5]


def test_a_near_miss_group_takes_its_median_size():

    items = [_cand("a", 10, {"x": 1}), _cand("b", 12, {"x": 1}), _cand("c", 14, {"x": 1})]
    group = _near_miss_group(items, [0, 1, 2], 0.6)

    assert group.similarity == 0.6
    assert group.size == 12
    assert group.member_count == 3
    assert group.redundancy == 12 * 2


def test_a_two_member_near_miss_group_ranks_by_its_larger_member():
    """With two members the median index is 1, so the group is as big as the larger one."""
    items = [_cand("a", 10, {"x": 1}), _cand("b", 14, {"x": 1})]

    group = _near_miss_group(items, [0, 1], 0.9)

    assert group.size == 14
    assert group.redundancy == 14


def test_near_miss_groups_tied_on_similarity_and_redundancy_rank_larger_first(monkeypatch):
    # The smaller group is discovered first. Both save 60 nodes at 0.9 similarity.
    items = [
        _cand("a", 30, {"x": 27}),
        _cand("b", 30, {"x": 30}),
        _cand("c", 30, {"x": 30}),
        _cand("d", 60, {"y": 54}),
        _cand("e", 60, {"y": 60}),
    ]
    monkeypatch.setattr(duplicates, "_near_miss_candidates", lambda sized: items)

    first, second = compute_near_duplicates([], {}, min_similarity=0.8).groups

    assert first.similarity == second.similarity == 0.9
    assert first.redundancy == second.redundancy == 60
    assert (first.size, second.size) == (60, 30)


def test_exact_copies_do_not_lift_a_near_miss_group_in_the_ranking(monkeypatch):
    """Both pairs are Jaccard 0.9. The small one has 14 copies of one side: counted as
    members that is 10 * 15 = 150 against the big pair's 100, as shapes 10 against 100."""
    small = _cand("small", 10, {"x": 10})
    copies = tuple(
        (f"copy{i}", f"copy{i}.py", make_fn(f"copy{i}", shape="s-small", size=10, line=1))
        for i in range(15)
    )
    items = [
        small._replace(copies=copies),
        _cand("small_gapped", 10, {"x": 9}),
        _cand("big", 100, {"y": 100}),
        _cand("big_gapped", 100, {"y": 90}),
    ]
    monkeypatch.setattr(duplicates, "_near_miss_candidates", lambda sized: items)

    big, little = compute_near_duplicates([], {}, min_similarity=0.8).groups

    assert big.similarity == little.similarity == 0.9
    assert (big.size, little.size) == (100, 10)
    assert little.redundancy > big.redundancy
