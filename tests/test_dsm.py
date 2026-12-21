from __future__ import annotations

import re
from itertools import permutations
from pathlib import Path

import networkx as nx
import pytest
from pydantic import ValidationError

from archy import dsm_fas
from archy.dsm import (
    DSM,
    SUMMARY_BACK_EDGE_SAMPLE,
    DSMCell,
    DSMGroup,
    DSMSummary,
    build_dsm,
    diff_dsm,
    dsm_from_dict,
    read_dsm,
    render_ascii,
    render_diff_text,
    render_json,
    summarize_dsm,
    write_dsm,
)
from archy.graph import suggest_modules


def _g(*edges: tuple[str, str], calls: dict[tuple[str, str], int] | None = None) -> nx.DiGraph:
    g: nx.DiGraph = nx.DiGraph()
    for u, v in edges:
        cc = (calls or {}).get((u, v), 0)
        g.add_edge(u, v, lines=(1,), call_count=cc)
    return g


def _externalize(g: nx.DiGraph, *names: str) -> nx.DiGraph:
    for n in names:
        g.add_node(n, external=True)
    return g


# --- summarize_dsm ------------------------------------------------------------


def test_summarize_dsm_derives_counts_and_back_edges():
    # a<->b is a 2-cycle (one direction is a back-edge in any ordering); c->b is
    # an extra forward edge. summarize_dsm must reproduce the DSM's own counts.
    dsm = build_dsm(_g(("a", "b"), ("b", "a"), ("c", "b")), group_by="topological")
    summary = summarize_dsm(dsm)

    assert isinstance(summary, DSMSummary)
    assert summary.group_by == "topological"
    assert summary.module_count == len(dsm.ordering) == 3
    assert summary.cell_count == len(dsm.cells) == 3
    assert summary.group_count == len(dsm.groups)
    assert tuple(g.size for g in summary.groups) == tuple(len(g.members) for g in dsm.groups)
    assert sum(g.size for g in summary.groups) == summary.module_count

    # Back-edges: cells whose source sits later than the target in the ordering
    # (row > col). Recompute to cross-check this layout measure.
    expected_back = [(dsm.ordering[c.row], dsm.ordering[c.col]) for c in dsm.cells if c.row > c.col]
    assert summary.back_edge_count == len(expected_back)
    assert set(summary.back_edges) <= set(expected_back)
    assert len(summary.back_edges) == min(len(expected_back), SUMMARY_BACK_EDGE_SAMPLE)


def test_summarize_dsm_counts_cross_group_coupling():
    """Two disjoint communities joined by a single edge, asserted as literals.

    The earlier version rebuilt `group_of` by walking `dsm.groups` and recounted
    the mismatch exactly as `summarize_dsm` does, so both sides moved together.
    Collapsing community detection to one group made the expected count 0 and
    the actual count 0, and the test passed (#439). The grouping itself has to
    be pinned, or the count it feeds means nothing.
    """
    dsm = build_dsm(_g(("a", "b"), ("c", "d"), ("b", "c")), group_by="community")

    summary = summarize_dsm(dsm)

    # Order-independent: which community networkx enumerates first is an
    # artifact of greedy modularity's merge order, not a contract, and pinning
    # it would fail on a tie-breaking change that leaves the count correct.
    assert {g.members for g in dsm.groups} == {("a", "b"), ("c", "d")}
    assert summary.group_count == 2
    # Only `b -> c` spans the two communities; `a -> b` and `c -> d` are internal.
    assert summary.cross_group_edge_count == 1


# Two communities, each importer ordered after what it imports: greedy
# modularity puts `z1` after `a1`/`a2`, so its forward edges sit below the
# diagonal of the community layout although the graph has no cycle.
_TWO_BLOCKS = (
    ("z1", "a1"),
    ("z1", "a2"),
    ("a1", "a2"),
    ("z2", "b1"),
    ("z2", "b2"),
    ("b1", "b2"),
    ("a2", "b1"),
)


@pytest.mark.parametrize("group_by", ["community", "layer", "topological"])
def test_summarize_dsm_acyclic_project_has_no_back_edges_in_any_grouping(group_by: str):
    """#1213: `community` is the default and counted every below-diagonal cell."""
    dsm = build_dsm(_g(*_TWO_BLOCKS), group_by=group_by)  # ty: ignore[invalid-argument-type]

    dumped = summarize_dsm(dsm).model_dump()

    assert dumped["back_edge_count"] == 0
    assert dumped["back_edges"] == ()


def test_community_layout_puts_forward_edges_below_the_diagonal():
    """The comparison case: the fixture above does put cells below the diagonal."""
    dsm = build_dsm(_g(*_TWO_BLOCKS), group_by="community")

    assert sum(1 for c in dsm.cells if c.row > c.col) == 4


@pytest.mark.parametrize("group_by", ["community", "layer", "topological"])
def test_summarize_dsm_cyclic_project_names_the_same_back_edge_in_every_grouping(group_by: str):
    """`b2 -> a1` closes the cycle a1 -> a2 -> b1 -> b2 -> a1."""
    dsm = build_dsm(_g(*_TWO_BLOCKS, ("b2", "a1")), group_by=group_by)  # ty: ignore[invalid-argument-type]

    dumped = summarize_dsm(dsm).model_dump()

    assert dumped["back_edge_count"] == 1
    assert dumped["back_edges"] == (("b2", "a1"),)


@pytest.mark.parametrize("group_by", ["community", "layer", "topological"])
def test_isomorphic_cycles_report_the_same_back_edge_count(group_by: str):
    """#1598: rotating the labels of one cycle must not change the count."""
    forward = summarize_dsm(
        build_dsm(_g(("a", "b"), ("b", "c"), ("c", "a")), group_by=group_by)  # ty: ignore[invalid-argument-type]
    )
    rotated = summarize_dsm(
        build_dsm(_g(("a", "c"), ("c", "b"), ("b", "a")), group_by=group_by)  # ty: ignore[invalid-argument-type]
    )

    assert [forward.back_edge_count, rotated.back_edge_count] == [1, 1]


def test_scc_order_minimises_back_edges():
    """A rotated 4-cycle has three back edges alphabetically, but only one is needed."""
    graph = _g(("a", "d"), ("d", "c"), ("c", "b"), ("b", "a"))
    summary = summarize_dsm(build_dsm(graph, group_by="topological"))

    alphabetical = sum(
        1
        for source, target in graph.edges
        if tuple("abcd").index(source) > tuple("abcd").index(target)
    )
    best = min(
        sum(1 for source, target in graph.edges if order.index(source) > order.index(target))
        for order in permutations("abcd")
    )

    assert alphabetical == 3
    assert best == 1
    assert summary.back_edge_count == best


def test_large_scc_greedy_order_still_minimises_a_simple_cycle():
    """Above the exact-DP limit, a 17-cycle still needs only its closing edge."""
    nodes = [f"m{i:02}" for i in range(17)]
    edges = [(nodes[i], nodes[(i + 1) % len(nodes)]) for i in range(len(nodes))]
    summary = summarize_dsm(build_dsm(_g(*edges), group_by="topological"))

    assert summary.back_edge_count == 1


def test_summarize_dsm_back_edge_sample_is_the_same_in_every_grouping():
    """Past the cap, the listed sample must not depend on the layout."""
    # A complete digraph keeps the count above the cap however its SCC is
    # ordered; after #1598 the old sparse fixture can be laid out with only six
    # back edges, which no longer exercises the sample bound.
    nodes = [f"m{i}" for i in range(1, 8)]
    graph = _g(*((u, v) for u in nodes for v in nodes if u != v))

    samples = {
        group_by: summarize_dsm(build_dsm(graph, group_by=group_by)).back_edges
        for group_by in ("community", "layer", "topological")
    }

    assert len(samples["topological"]) == SUMMARY_BACK_EDGE_SAMPLE
    assert samples["community"] == samples["layer"] == samples["topological"]


def test_summarize_dsm_back_edge_sample_is_the_same_with_independent_cycles():
    """Two cycles with no edge between them can swap ranks between groupings."""
    small = [f"a{i}" for i in range(4)]
    large = [f"b{i}" for i in range(5)]
    graph = _g(*((u, v) for part in (small, large) for u in part for v in part if u != v))

    samples = {
        group_by: summarize_dsm(build_dsm(graph, group_by=group_by))
        for group_by in ("community", "layer", "topological")
    }

    assert {s.back_edge_count for s in samples.values()} == {16}
    assert samples["community"].back_edges == samples["layer"].back_edges
    assert samples["layer"].back_edges == samples["topological"].back_edges


def test_summarize_dsm_back_edge_sample_is_capped():
    # A fully-connected 8-node graph has many back-edges; the count is exact but
    # the listed sample is bounded.
    nodes = "abcdefgh"
    edges = [(u, v) for u in nodes for v in nodes if u != v]
    summary = summarize_dsm(build_dsm(_g(*edges), group_by="topological"))
    assert summary.back_edge_count > SUMMARY_BACK_EDGE_SAMPLE
    assert len(summary.back_edges) == SUMMARY_BACK_EDGE_SAMPLE


# --- Builder: basic shapes ----------------------------------------------------


def test_build_dsm_empty_graph():
    dsm = build_dsm(nx.DiGraph())
    assert dsm.ordering == ()
    assert dsm.cells == ()
    assert dsm.groups == ()


def test_build_dsm_single_node():
    g = nx.DiGraph()
    g.add_node("a")
    dsm = build_dsm(g)
    assert dsm.ordering == ("a",)
    assert dsm.cells == ()
    assert len(dsm.groups) == 1


def test_build_dsm_excludes_external_nodes():
    g = _g(("a", "b"))
    _externalize(g, "stdlib_thing")
    g.add_edge("a", "stdlib_thing")
    dsm = build_dsm(g)
    assert "stdlib_thing" not in dsm.ordering
    assert all(
        dsm.ordering[c.row] != "stdlib_thing" and dsm.ordering[c.col] != "stdlib_thing"
        for c in dsm.cells
    )


def test_build_dsm_cells_cover_all_internal_edges():
    g = _g(("a", "b"), ("b", "c"), ("a", "c"))
    dsm = build_dsm(g)
    assert len(dsm.cells) == 3
    edge_names = {(dsm.ordering[c.row], dsm.ordering[c.col]) for c in dsm.cells}
    assert edge_names == {("a", "b"), ("b", "c"), ("a", "c")}


# --- Builder: weight modes ----------------------------------------------------


def test_build_dsm_imports_weight_is_one():
    g = _g(("a", "b"), calls={("a", "b"): 17})
    dsm = build_dsm(g, weight="imports")
    assert dsm.cells[0].weight == 1.0


def test_build_dsm_calls_weight_uses_call_count():
    g = _g(("a", "b"), calls={("a", "b"): 17})
    dsm = build_dsm(g, weight="calls")
    assert dsm.cells[0].weight == 17.0


def test_build_dsm_calls_weight_falls_back_to_one_for_import_only_edges():
    g = _g(("a", "b"))  # call_count=0
    dsm = build_dsm(g, weight="calls")
    assert dsm.cells[0].weight == 1.0


# --- Builder: grouping modes --------------------------------------------------


def test_group_by_topological_puts_dag_nodes_in_topo_order():
    g = _g(("a", "b"), ("b", "c"))
    dsm = build_dsm(g, group_by="topological")
    pos = {n: i for i, n in enumerate(dsm.ordering)}
    assert pos["a"] < pos["b"] < pos["c"]


def test_group_by_topological_isolates_scc_into_its_own_group():
    g = _g(("a", "b"), ("b", "a"), ("b", "c"))
    dsm = build_dsm(g, group_by="topological")
    scc_groups = [g for g in dsm.groups if g.label.startswith("SCC-")]
    assert len(scc_groups) == 1
    assert set(scc_groups[0].members) == {"a", "b"}


def test_group_by_topological_dag_only_no_scc_groups():
    g = _g(("a", "b"), ("b", "c"))
    dsm = build_dsm(g, group_by="topological")
    assert all(not group.label.startswith("SCC-") for group in dsm.groups)


def test_group_by_community_produces_at_least_one_group():
    g = _g(("a", "b"), ("c", "d"), ("e", "f"))
    dsm = build_dsm(g, group_by="community")
    assert len(dsm.groups) >= 1
    members = {m for grp in dsm.groups for m in grp.members}
    assert members == set(dsm.ordering)


def test_group_by_layer_assigns_depths():
    g = _g(("a", "b"), ("b", "c"), ("c", "d"))
    dsm = build_dsm(g, group_by="layer")
    layer_labels = [grp.label for grp in dsm.groups]
    assert any("Layer-0" in lbl for lbl in layer_labels)
    assert any("Layer-3" in lbl for lbl in layer_labels)


# --- Builder: focus filter ----------------------------------------------------


def test_focus_filter_includes_only_neighborhood():
    g = _g(("a", "b"), ("b", "c"), ("c", "d"), ("e", "f"))
    dsm = build_dsm(g, focus="b", focus_depth=1)
    assert set(dsm.ordering) == {"a", "b", "c"}


def test_focus_filter_depth_two_grows_neighborhood():
    g = _g(("a", "b"), ("b", "c"), ("c", "d"), ("d", "e"))
    dsm = build_dsm(g, focus="c", focus_depth=2)
    assert set(dsm.ordering) == {"a", "b", "c", "d", "e"}


def test_focus_filter_unknown_node_is_refused():
    """An empty matrix reports 0 back-edges, the same as a clean project (#625)."""
    g = _g(("a", "b"))
    with pytest.raises(ValueError, match="focus 'nope' is not an internal module"):
        build_dsm(g, focus="nope")


def test_package_filter_matching_nothing_is_refused():
    g = _g(("pkg.a", "pkg.b"))
    with pytest.raises(ValueError, match="package 'pkgg' matches no internal module"):
        build_dsm(g, package="pkgg")


def test_package_prefix_must_end_at_a_dot_boundary():
    """`pk` is a string prefix of `pkg.a` but not a package of it."""
    g = _g(("pkg.a", "pkg.b"))
    with pytest.raises(ValueError, match="package 'pk' matches no internal module"):
        build_dsm(g, package="pk")


def test_focus_outside_the_package_is_refused_and_says_so():
    g = _g(("pkg.a", "pkg.b"), ("other.c", "other.d"))
    # Both names exist; only the combination is empty, so the message must name the package.
    assert "other.c" in g
    with pytest.raises(
        ValueError,
        match=re.escape("focus 'other.c' is not an internal module within package 'pkg'"),
    ):
        build_dsm(g, focus="other.c", package="pkg")


def test_unmatched_focus_and_package_name_the_near_misses():
    """The refusal names what the typo was probably meant to be (#643)."""
    g = _g(("myapp.core", "myapp.util"), ("other.c", "other.d"))
    with pytest.raises(ValueError) as caught:
        build_dsm(g, focus="myapp.cor", suggest=suggest_modules)
    assert str(caught.value) == (
        "focus 'myapp.cor' is not an internal module; did you mean myapp.core?"
    )
    with pytest.raises(ValueError) as caught:
        build_dsm(g, package="myap.", suggest=suggest_modules)
    assert str(caught.value) == (
        "package 'myap.' matches no internal module; did you mean myapp.core, myapp.util?"
    )


def test_focus_near_misses_come_from_inside_the_package():
    """`other.cc` is close to `other.c`, but that is outside the package asked for."""
    g = _g(("pkg.a", "pkg.b"), ("other.c", "other.d"))
    with pytest.raises(ValueError) as caught:
        build_dsm(g, focus="other.cc", package="pkg", suggest=suggest_modules)
    assert str(caught.value) == "focus 'other.cc' is not an internal module within package 'pkg'"
    with pytest.raises(ValueError) as caught:
        build_dsm(g, focus="pkg.bb", package="pkg", suggest=suggest_modules)
    assert str(caught.value) == (
        "focus 'pkg.bb' is not an internal module within package 'pkg'; did you mean pkg.b?"
    )


def test_unmatched_name_with_no_near_miss_keeps_the_plain_refusal():
    g = _g(("myapp.core", "myapp.util"))
    with pytest.raises(ValueError) as caught:
        build_dsm(g, focus="zzz", suggest=suggest_modules)
    assert str(caught.value) == "focus 'zzz' is not an internal module"
    with pytest.raises(ValueError) as caught:
        build_dsm(g, package="zzz", suggest=suggest_modules)
    assert str(caught.value) == "package 'zzz' matches no internal module"


# --- Builder: package filter --------------------------------------------------


def test_package_filter_keeps_prefix_matches():
    g = _g(("pkg.a", "pkg.b"), ("pkg.b", "other.c"))
    dsm = build_dsm(g, package="pkg")
    assert set(dsm.ordering) == {"pkg.a", "pkg.b"}


def test_package_filter_exact_match_is_kept():
    g = nx.DiGraph()
    g.add_node("pkg")
    g.add_edge("pkg", "pkg.sub")
    dsm = build_dsm(g, package="pkg")
    assert "pkg" in dsm.ordering
    assert "pkg.sub" in dsm.ordering


def test_package_filter_does_not_match_substring_inside_name():
    g = _g(("mypkg.a", "pkg.b"))
    dsm = build_dsm(g, package="pkg")
    assert "mypkg.a" not in dsm.ordering


# --- ASCII renderer -----------------------------------------------------------


def test_render_ascii_empty():
    dsm = build_dsm(nx.DiGraph())
    out = render_ascii(dsm)
    assert "empty graph" in out


def test_render_ascii_rejects_oversized():
    g = nx.DiGraph()
    for i in range(10):
        g.add_node(f"m{i}")
    dsm = build_dsm(g)
    out = render_ascii(dsm, max_nodes=5)
    assert "exceeds max_nodes" in out
    assert "--focus" in out


def test_render_ascii_basic_grid_includes_module_names():
    g = _g(("a", "b"), ("b", "c"))
    dsm = build_dsm(g, group_by="topological")
    out = render_ascii(dsm)
    # Assert the legend and grid LINES. `"a" in out` and `"c" in out` were both
    # satisfied by the header string `group=topological` on its own, so they
    # passed with the entire legend and matrix deleted (#441).
    squeezed = [" ".join(line.split()) for line in out.splitlines()]
    assert "1: a" in squeezed
    assert "2: b" in squeezed
    assert "3: c" in squeezed
    # Row i marks an X in the column of each module it imports: a -> b, b -> c.
    assert "1 a \\ X ." in squeezed
    assert "2 b . \\ X" in squeezed
    assert "3 c . . \\" in squeezed


def test_render_ascii_diagonal_uses_backslash_marker():
    g = _g(("a", "b"))
    dsm = build_dsm(g, group_by="topological")
    out = render_ascii(dsm)
    assert "\\" in out


# --- JSON renderer ------------------------------------------------------------


def test_render_json_roundtrip():
    g = _g(("a", "b"), ("b", "c"))
    dsm = build_dsm(g, group_by="community", weight="imports")
    payload = render_json(dsm)
    restored = dsm_from_dict(payload)
    assert restored.ordering == dsm.ordering
    assert restored.cells == dsm.cells
    assert restored.groups == dsm.groups
    assert restored.group_by == dsm.group_by
    assert restored.weight == dsm.weight


def test_render_json_keys_are_stable():
    g = _g(("a", "b"))
    dsm = build_dsm(g)
    payload = render_json(dsm)
    assert set(payload.keys()) == {"n", "group_by", "weight", "ordering", "groups", "cells"}
    assert payload["n"] == 2


# --- Persistence --------------------------------------------------------------


def test_write_and_read_dsm_roundtrip(tmp_path: Path):
    g = _g(("a", "b"), ("b", "c"))
    dsm = build_dsm(g)
    out = tmp_path / "nested" / "dsm.json"
    write_dsm(dsm, out)
    assert out.exists()
    loaded = read_dsm(out)
    assert loaded == dsm


def test_read_dsm_missing_file_returns_none(tmp_path: Path):
    assert read_dsm(tmp_path / "absent.json") is None


# --- Diff ---------------------------------------------------------------------


def test_diff_dsm_identifies_added_edge():
    before = build_dsm(_g(("a", "b")))
    after = build_dsm(_g(("a", "b"), ("b", "c")))
    diff = diff_dsm(before, after)
    assert any(after.ordering[c.row] == "b" and after.ordering[c.col] == "c" for c in diff.added)
    assert not diff.removed


def test_diff_dsm_identifies_removed_edge():
    before = build_dsm(_g(("a", "b"), ("b", "c")))
    after = build_dsm(_g(("a", "b")))
    diff = diff_dsm(before, after)
    assert len(diff.removed) == 1
    assert not diff.added


def test_diff_dsm_detects_new_back_edge():
    before = build_dsm(_g(("a", "b"), ("b", "c")), group_by="topological")
    after = build_dsm(_g(("a", "b"), ("b", "c"), ("c", "a")), group_by="topological")
    diff = diff_dsm(before, after)
    assert diff.new_back_edges, "introducing c->a (a cycle) must be flagged"


@pytest.mark.parametrize(("source", "target"), [("pkg.b", "pkg.a"), ("pkg.a", "pkg.z")])
def test_diff_dsm_cycle_closing_edge_is_independent_of_name_order(source: str, target: str):
    """The reverse edge exists; adding source -> target closes exactly one 2-cycle."""
    before = build_dsm(_g((target, source)), group_by="topological")
    after = build_dsm(_g((target, source), (source, target)), group_by="topological")
    after_pos = {name: i for i, name in enumerate(after.ordering)}
    if source == "pkg.a":
        assert after_pos[source] < after_pos[target]
    else:
        assert after_pos[source] > after_pos[target]

    diff = diff_dsm(before, after)

    assert [(after.ordering[c.row], after.ordering[c.col]) for c in diff.new_back_edges] == [
        (source, target)
    ]


@pytest.mark.parametrize("edge", [("a", "c"), ("c", "a")])
def test_diff_dsm_addition_within_existing_scc_is_not_a_new_back_edge(edge: tuple[str, str]):
    graph = _g(("a", "b"), ("b", "c"), ("c", "d"), ("d", "a"))
    before = build_dsm(graph, group_by="topological")
    graph.add_edge(*edge)
    after = build_dsm(graph, group_by="topological")

    diff = diff_dsm(before, after)

    assert len(diff.added) == 1
    assert diff.new_back_edges == ()


@pytest.mark.parametrize(
    ("before_edges", "after_edges", "expected"),
    [
        # Both additions join a new module to a previously isolated module.
        ([], [("a", "z"), ("z", "a")], {("a", "z"), ("z", "a")}),
        # Both endpoints can be absent from the baseline.
        ([], [("x", "z"), ("z", "x")], {("x", "z"), ("z", "x")}),
        # Neither addition closes the 3-cycle on its own; both must be named.
        ([("c", "a")], [("c", "a"), ("a", "b"), ("b", "c")], {("a", "b"), ("b", "c")}),
        # Merge two cyclic components, previously joined in only one direction.
        (
            [("a", "b"), ("b", "a"), ("b", "c"), ("c", "d"), ("d", "c")],
            [("a", "b"), ("b", "a"), ("b", "c"), ("c", "d"), ("d", "c"), ("d", "a")],
            {("d", "a")},
        ),
        # Removing b also removes its cycle; the new a -> c remains acyclic.
        ([("a", "b"), ("b", "a")], [("a", "c")], set()),
        # Break one cycle while closing a different one.
        (
            [("a", "b"), ("b", "a"), ("c", "d")],
            [("b", "a"), ("c", "d"), ("d", "c")],
            {("d", "c")},
        ),
        # A self-loop on a new module is excluded, just as on an existing one.
        ([], [("z", "z")], set()),
        # A cycle made inside the members of one the edit also broke.
        (
            [("a", "b"), ("b", "c"), ("c", "a")],
            [("a", "b"), ("b", "c"), ("b", "a")],
            {("b", "a")},
        ),
        # A cycle that only split off a larger one has no closing edge.
        (
            [("a", "b"), ("b", "a"), ("b", "c"), ("c", "a")],
            [("a", "b"), ("b", "a"), ("b", "c")],
            set(),
        ),
    ],
)
def test_diff_dsm_component_changes(before_edges, after_edges, expected):
    graph = _g(*before_edges)
    graph.add_node("a")
    before = build_dsm(graph, group_by="topological")
    after = build_dsm(_g(*after_edges), group_by="topological")

    diff = diff_dsm(before, after)

    assert {(after.ordering[c.row], after.ordering[c.col]) for c in diff.new_back_edges} == expected


@pytest.mark.parametrize("group_by", ["community", "layer", "topological"])
@pytest.mark.parametrize("filters", [{}, {"package": "pkg"}, {"focus": "pkg.a", "focus_depth": 1}])
def test_diff_dsm_cycle_closing_edge_ignores_layout_with_filters(group_by, filters):
    graph = _g(("pkg.z", "pkg.a"), ("other.x", "other.y"))
    before = build_dsm(graph, group_by=group_by, **filters)
    graph.add_edge("pkg.a", "pkg.z")
    after = build_dsm(graph, group_by=group_by, **filters)

    diff = diff_dsm(before, after)

    assert [(after.ordering[c.row], after.ordering[c.col]) for c in diff.new_back_edges] == [
        ("pkg.a", "pkg.z")
    ]


def test_diff_dsm_detects_weight_change():
    before = build_dsm(_g(("a", "b"), calls={("a", "b"): 1}), weight="calls")
    after = build_dsm(_g(("a", "b"), calls={("a", "b"): 5}), weight="calls")
    diff = diff_dsm(before, after)
    assert len(diff.weight_changed) == 1
    before_cell, after_cell = diff.weight_changed[0]
    assert before_cell.weight == 1.0
    assert after_cell.weight == 5.0


def test_diff_dsm_reports_node_additions_and_removals():
    before = build_dsm(_g(("a", "b")))
    g_after = _g(("a", "b"))
    g_after.add_node("c")
    after = build_dsm(g_after)
    diff = diff_dsm(before, after)
    assert "c" in diff.nodes_added
    assert not diff.nodes_removed


def test_diff_dsm_identity_diff_is_empty():
    g = _g(("a", "b"), ("b", "c"))
    dsm = build_dsm(g)
    diff = diff_dsm(dsm, dsm)
    assert not diff.added
    assert not diff.removed
    assert not diff.weight_changed
    assert not diff.new_back_edges


def test_render_diff_text_mentions_new_back_edges():
    before = build_dsm(_g(("a", "b"), ("b", "c")), group_by="topological")
    after = build_dsm(_g(("a", "b"), ("b", "c"), ("c", "a")), group_by="topological")
    diff = diff_dsm(before, after)
    text = render_diff_text(diff, after, before)
    assert "Cycle-closing edges (1):" in text
    assert "c -> a" in text or "c -&gt; a" in text


def test_render_diff_text_names_removed_edges_from_before_ordering():
    # Removed cells index `before`, not `after`. Rendering them with names (via
    # before) must be correct and symmetric with added edges, and must not be
    # misread as `after` positions even when node removal shifts the ordering.
    before = build_dsm(_g(("a", "b"), ("b", "c")))
    after = build_dsm(_g(("a", "c")))  # b removed; edges a->b and b->c gone
    diff = diff_dsm(before, after)
    text = render_diff_text(diff, after, before)
    assert "Removed edges" in text
    assert "a -> b" in text
    assert "b -> c" in text
    # The bare positional form the old renderer emitted must be gone.
    assert "cell (" not in text


def test_render_diff_text_removed_edges_never_index_after():
    # Regression for the latent blocker: a removed cell's (row, col) is a
    # before-ordering index that can exceed len(after.ordering); rendering must
    # resolve it against before and never raise.
    before = build_dsm(_g(("a", "b"), ("b", "c"), ("c", "d"), ("d", "e")))
    after = build_dsm(_g(("a", "b")))  # most nodes/edges removed
    diff = diff_dsm(before, after)
    text = render_diff_text(diff, after, before)  # must not raise IndexError
    assert "d -> e" in text


def test_group_by_topological_scc_labels_are_sequential():
    # SCC labels must number sequentially (SCC-0, SCC-1, ...) even when DAG
    # groups are interleaved; using len(groups) skipped numbers.
    # Two independent SCCs separated by a DAG singleton chain.
    g = _g(
        ("a", "b"),
        ("b", "a"),  # SCC #0: {a, b}
        ("b", "m"),  # m: DAG singleton between the two SCCs
        ("m", "x"),
        ("x", "y"),
        ("y", "x"),  # SCC #1: {x, y}
    )
    dsm = build_dsm(g, group_by="topological")
    scc_labels = [grp.label for grp in dsm.groups if grp.label.startswith("SCC-")]
    assert scc_labels == [f"SCC-{i}" for i in range(len(scc_labels))]


# --- Model validation ---------------------------------------------------------


def test_dsm_models_are_frozen():
    cell = DSMCell(row=0, col=1, weight=1.0)
    with pytest.raises(ValidationError):
        cell.row = 99  # type: ignore[misc]
    group = DSMGroup(label="x", members=("a",))
    with pytest.raises(ValidationError):
        group.label = "y"  # type: ignore[misc]
    dsm = DSM(
        ordering=("a",), groups=(group,), cells=(cell,), group_by="community", weight="imports"
    )
    with pytest.raises(ValidationError):
        dsm.ordering = ()  # type: ignore[misc]


def test_back_edge_count_is_strict_and_excludes_self_loops():
    """Pin the count as a literal, and put a self-loop in the fixture.

    Every other test of this number recomputes `c.row > c.col` from the same
    cells `build_dsm` produced, so it moves with the implementation. #438
    verified that loosening the predicate to `>=` left the whole suite green.
    This count is the layout measure that `archy render` prints.

    The self-loop is the discriminating half: `b -> b` sits on the diagonal,
    where `row == col`. It is not a back edge, and only a fixture containing
    one can tell a strict comparison from a loose one.
    """
    g = _g(("a", "b"), ("b", "c"), ("c", "a"), ("b", "b"))

    dsm = build_dsm(g, group_by="topological", weight="imports")
    summary = summarize_dsm(dsm)

    assert dsm.ordering == ("a", "b", "c")
    # `c -> a` is the only edge pointing back up the ordering.
    assert summary.back_edge_count == 1
    assert list(summary.back_edges) == [("c", "a")]
    # The diagonal cell exists; it just is not a back edge.
    assert any(c.row == c.col for c in dsm.cells)


def _chain_dsm(n: int, *, group_by: str = "community") -> DSM:
    """`m0 -> m1 -> ... -> m(n-1)`, built through the public builder."""
    edges = [(f"m{i}", f"m{i + 1}") for i in range(n - 1)]
    return build_dsm(_g(*edges), group_by=group_by)  # ty: ignore[invalid-argument-type]


def test_render_ascii_lists_groups_with_index_ranges_except_for_topological():
    grouped = render_ascii(_chain_dsm(4, group_by="layer"))
    topological = render_ascii(_chain_dsm(4, group_by="topological"))

    assert "Groups:" in grouped
    assert re.search(r"\[1-1\] Layer-0", grouped)
    assert "Groups:" not in topological


def test_render_ascii_shortens_a_label_only_past_the_label_width():
    exactly = render_ascii(_chain_dsm(2), label_width=2)  # "m0" is exactly 2 wide
    longer = render_ascii(_chain_dsm(2), label_width=3, max_nodes=80)
    over = render_ascii(_chain_dsm(2), label_width=1)  # "m0" is one past the width

    assert " m0 " in exactly
    assert "..." not in longer
    assert "..." in over


def _added_only_diff(count: int) -> str:
    """Text for a diff that only adds `count` edges, none of them backward."""
    before = build_dsm(_g(("a", "b")))
    names = ["a", "b"] + [f"x{i}" for i in range(count)]
    after = DSM(
        ordering=tuple(names),
        groups=(),
        cells=tuple(DSMCell(row=0, col=i + 2, weight=1.0) for i in range(count)),
        group_by="community",
        weight="imports",
    )
    return render_diff_text(diff_dsm(before, after), after, before)


def test_diff_text_caps_added_edges_at_ten_and_says_how_many_more():
    twelve = _added_only_diff(12)
    ten = _added_only_diff(10)

    assert "Added edges (12):" in twelve
    assert twelve.count("a -> x") == 10
    assert "... and 2 more" in twelve
    assert "Added edges (10):" in ten
    assert ten.count("a -> x") == 10
    assert "more" not in ten


def test_a_new_self_edge_is_not_a_back_edge():
    before = build_dsm(_g(("a", "b")))
    after = build_dsm(_g(("a", "b"), ("b", "b")))

    assert any(c.row == c.col for c in diff_dsm(before, after).added)
    assert diff_dsm(before, after).new_back_edges == ()


def test_greedy_order_peels_by_degrees_that_shrink_as_vertices_leave(monkeypatch):
    """Hand-worked on a-c, b-a, c-b, c-d, d-a, d-c (source depends on target).

    Out/in degrees are a 1/2, b 1/1, c 2/2, d 2/1. No source or sink, so d (the
    largest out minus in) goes to the front. That leaves a, b and c at 1/1, so the
    name picks a for the front. Then b has no outgoing edge and goes to the back,
    which leaves c with none either, so it goes just before b.
    """
    monkeypatch.setattr(dsm_fas, "_FAS_EXACT_LIMIT", 1)
    edges = [("a", "c"), ("b", "a"), ("c", "b"), ("c", "d"), ("d", "a"), ("d", "c")]
    graph = _g(*edges)

    assert dsm_fas.back_edge_order(graph, "abcd") == ("d", "a", "c", "b")


def test_render_ascii_rules_columns_and_separates_group_blocks():
    """a depends on b, so b is Layer-0 and a Layer-1 and each is its own block."""
    dsm = build_dsm(_g(("a", "b")), group_by="layer")

    assert render_ascii(dsm, label_width=4).splitlines()[-5:] == [
        "        1 | 2",
        "        --+--",
        "1 a    \\ | X",
        "",
        "2 b    . | \\",
    ]
