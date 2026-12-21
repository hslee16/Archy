"""Exact clustering of matching shapes by `compute_duplicates`, on hand-made inputs."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.complexity import (
    FunctionComplexity,
)
from archy.duplicates import (
    DEFAULT_MIN_SIZE,
    compute_duplicates,
)
from archy.graph import Module
from archy.parser import ParseResult
from tests.duplicates_helpers import make_fn


def _project(mods: dict[str, list[FunctionComplexity]]):
    modules = [
        Module(qualname=q, path=Path(f"/src/{q.replace('.', '/')}.py"), is_package=False)
        for q in mods
    ]
    parse_results = {
        q: ParseResult(imports=(), has_errors=False, functions=tuple(fns))
        for q, fns in mods.items()
    }
    return modules, parse_results


def test_clusters_matching_shapes_across_modules():
    modules, results = _project(
        {
            "pkg.a": [make_fn("f", shape="H1", size=30, line=1)],
            "pkg.b": [make_fn("g", shape="H1", size=30, line=5)],
        }
    )
    groups = compute_duplicates(modules, results)
    assert len(groups) == 1
    g = groups[0]
    assert g.shape_hash == "H1"
    assert g.member_count == 2
    assert g.redundancy == 30  # size * (count - 1)
    assert {m.module for m in g.members} == {"pkg.a", "pkg.b"}
    assert g.members[0].path == "/src/pkg/a.py"


def test_min_size_filters_trivial_functions():
    modules, results = _project(
        {
            "pkg.a": [make_fn("f", shape="H1", size=10, line=1)],
            "pkg.b": [make_fn("g", shape="H1", size=10, line=1)],
        }
    )
    assert compute_duplicates(modules, results, min_size=20) == []
    assert len(compute_duplicates(modules, results, min_size=5)) == 1


def test_singleton_shape_is_not_a_duplicate():
    modules, results = _project({"pkg.a": [make_fn("f", shape="H1", size=30, line=1)]})
    assert compute_duplicates(modules, results) == []


def test_groups_ranked_by_redundancy_desc():
    modules, results = _project(
        {
            "pkg.a": [
                make_fn("small1", shape="S", size=25, line=1),
                make_fn("big1", shape="B", size=40, line=10),
            ],
            "pkg.b": [
                make_fn("small2", shape="S", size=25, line=1),
                make_fn("big2", shape="B", size=40, line=10),
            ],
        }
    )
    # min_size=20 keeps both clusters (size 25 and 40); this asserts ranking, not the floor.
    groups = compute_duplicates(modules, results, min_size=20)
    assert [g.shape_hash for g in groups] == ["B", "S"]  # 40 redundancy before 25


def test_default_min_size_is_calibrated_to_30():
    # Locked by the FP spot-check (RESEARCH_METRICS.md section 12): trivial-boilerplate
    # false positives cluster below ~30 normalized nodes.
    assert DEFAULT_MIN_SIZE == 30


def test_deterministic_under_permuted_input():
    forward = _project(
        {
            "pkg.a": [make_fn("f", shape="H1", size=30, line=3)],
            "pkg.b": [make_fn("g", shape="H1", size=30, line=1)],
        }
    )
    reverse = _project(
        {
            "pkg.b": [make_fn("g", shape="H1", size=30, line=1)],
            "pkg.a": [make_fn("f", shape="H1", size=30, line=3)],
        }
    )
    assert compute_duplicates(*forward) == compute_duplicates(*reverse)


def test_exact_members_order_by_module_then_line_then_name():
    # In pkg.a, line order and name order disagree (zeta is first by line, alpha
    # by name), so a key that compares names before lines puts alpha first.
    # Input is fed out of order so that an unsorted pass fails too.
    modules, results = _project(
        {
            "pkg.b": [make_fn("g", shape="H1", size=30, line=5)],
            "pkg.a": [
                make_fn("alpha", shape="H1", size=30, line=10),
                make_fn("zeta", shape="H1", size=30, line=1),
            ],
        }
    )
    (group,) = compute_duplicates(modules, results)
    assert [(m.module, m.line, m.qualified_name) for m in group.members] == [
        ("pkg.a", 1, "zeta"),
        ("pkg.a", 10, "alpha"),
        ("pkg.b", 5, "g"),
    ]


def test_empty_input_yields_no_groups():
    assert compute_duplicates([], {}) == []


def test_min_members_below_2_is_rejected():
    with pytest.raises(ValueError, match="min_members must be >= 2"):
        compute_duplicates([], {}, min_members=1)


def test_functions_with_an_empty_shape_hash_are_never_clustered():
    modules, results = _project(
        {
            "pkg.a": [make_fn("f", shape="", size=30, line=1)],
            "pkg.b": [make_fn("g", shape="", size=30, line=5)],
        }
    )
    assert compute_duplicates(modules, results, min_size=30) == []
