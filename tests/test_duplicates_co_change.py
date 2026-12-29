"""Co-change demotion (#242): demote copies that never co-change in git."""

from __future__ import annotations

import pytest

from archy.coupling import CoChangeData
from archy.duplicates import (
    DuplicateGroup,
    _any_pair_co_changes,
    demote_independent,
    demote_with_git,
)
from archy.graph_models import Module
from tests.duplicates_helpers import path_group


def _primary(*paths: str) -> DuplicateGroup:
    """A primary-tier cluster with members at the given paths (co-change input)."""
    return path_group(*paths).model_copy(update={"category": "duplicate"})


@pytest.mark.parametrize("history", [False, True])
def test_git_demotion_limits_history_to_the_scan_and_abstains_outside_git(
    tmp_path, monkeypatch, history
):
    modules = [
        Module(qualname=name, path=tmp_path / f"{name}.py", is_package=False) for name in ("a", "b")
    ]
    paths = [str(m.path.resolve()) for m in modules]
    group = _primary(*paths)

    def cochange(root, *, keep_paths):
        assert root == tmp_path
        assert keep_paths == frozenset(paths)
        return CoChangeData(dict.fromkeys(paths, 20), {}) if history else None

    monkeypatch.setattr("archy.duplicates.git_cochange", cochange)
    [result] = demote_with_git([group], tmp_path, modules)
    if history:
        assert result.variant_reason == "independent"
    else:
        assert result == group


def test_independent_cluster_demotes_when_files_never_co_change():
    group = _primary("/a.py", "/b.py")
    # both files actively maintained (>= min_evidence) but no shared commits
    counts = {"/a.py": 20, "/b.py": 20}
    [out] = demote_independent(
        [group], counts=counts, pair_support={}, min_support=3, min_confidence=0.3, min_evidence=5
    )
    assert out.category == "variant"
    assert out.variant_reason == "independent"


def test_co_changing_cluster_stays_primary():
    group = _primary("/a.py", "/b.py")
    counts = {"/a.py": 20, "/b.py": 20}
    pair = {("/a.py", "/b.py"): 12}  # confidence 12/20 = 0.6 >= 0.3, support 12 >= 3
    [out] = demote_independent(
        [group], counts=counts, pair_support=pair, min_support=3, min_confidence=0.3, min_evidence=5
    )
    assert out.category == "duplicate"
    assert out.variant_reason is None


def test_evidence_guard_blocks_demotion_for_rarely_touched_file():
    # /b.py has too little history to conclude "deliberately independent";
    # absence of co-change is lack of data, so the cluster stays primary.
    group = _primary("/a.py", "/b.py")
    counts = {"/a.py": 20, "/b.py": 2}  # /b.py below min_evidence=5
    [out] = demote_independent(
        [group], counts=counts, pair_support={}, min_support=3, min_confidence=0.3, min_evidence=5
    )
    assert out.category == "duplicate"


def test_evidence_floor_is_inclusive_and_independent_of_min_support():
    # /b.py has exactly min_evidence (5) commits: enough history, so it demotes.
    # A file with 4 commits clears min_support (3) but not min_evidence (5): it stays.
    group = _primary("/a.py", "/b.py")
    kwargs = {"pair_support": {}, "min_support": 3, "min_confidence": 0.3, "min_evidence": 5}
    [at_floor] = demote_independent([group], counts={"/a.py": 20, "/b.py": 5}, **kwargs)
    [below] = demote_independent([group], counts={"/a.py": 20, "/b.py": 4}, **kwargs)
    assert at_floor.variant_reason == "independent"
    assert below.category == "duplicate"


def test_same_file_cluster_is_untouched():
    # Both members in one file -> co-change can't distinguish them; abstain
    # (same_class already covers this case).
    group = _primary("/a.py", "/a.py")
    [out] = demote_independent(
        [group], counts={"/a.py": 20}, pair_support={}, min_support=3, min_confidence=0.3
    )
    assert out.category == "duplicate"


def test_low_confidence_co_change_still_demotes():
    # They share a few commits but well below min_confidence -> still independent.
    group = _primary("/a.py", "/b.py")
    counts = {"/a.py": 100, "/b.py": 100}
    pair = {("/a.py", "/b.py"): 5}  # confidence 5/100 = 0.05 < 0.3
    [out] = demote_independent(
        [group], counts=counts, pair_support=pair, min_support=3, min_confidence=0.3, min_evidence=5
    )
    assert out.variant_reason == "independent"


@pytest.mark.parametrize(
    ("count_a", "count_b", "support", "category"),
    [
        # support at the floor (3) with confidence exactly 0.3 (3/10): they co-change, so it stays
        (10, 10, 3, "duplicate"),
        # one commit under the support floor, confidence 0.2: independent
        (10, 10, 2, "variant"),
        # support at the floor but confidence 3/11 = 0.27, just under 0.3: independent
        (11, 11, 3, "variant"),
        # every commit shared (confidence 1.0): co-change, so it stays
        (10, 10, 10, "duplicate"),
        # evidence exactly at the floor (5) and no shared commits: enough history to demote
        (5, 5, 0, "variant"),
        # one commit under the evidence floor: absence of co-change is lack of data, so it stays
        (5, 4, 0, "duplicate"),
    ],
)
def test_default_co_change_floors_decide_at_their_boundaries(count_a, count_b, support, category):
    """Pin the shipped defaults (support 3, confidence 0.3, evidence 5), which the tests above
    override with explicit values. Each row sits on one side of one floor, so moving a default
    or flipping an inclusive comparison to a strict one changes a row's category."""
    group = _primary("/a.py", "/b.py")
    pair = {("/a.py", "/b.py"): support} if support else {}
    [out] = demote_independent(
        [group], counts={"/a.py": count_a, "/b.py": count_b}, pair_support=pair
    )
    assert out.category == category


def test_co_change_abstains_for_files_with_no_commit_history_instead_of_dividing_by_zero():

    assert _any_pair_co_changes(["a.py", "b.py"], {}, {("a.py", "b.py"): 5}, (1, 0.5)) is False
    assert _any_pair_co_changes(
        ["a.py", "b.py"], {"a.py": 4, "b.py": 4}, {("a.py", "b.py"): 4}, (1, 0.5)
    )
