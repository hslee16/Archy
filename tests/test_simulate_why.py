"""`unmoved_axes`: one hand-worked fixture per reason `simulate` can give (#1724)."""

from __future__ import annotations

import json
from pathlib import Path

import networkx as nx
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_runs_diff import run_simulate
from archy.simulate import EdgeSpec, SimulateReport, find_simulate

SELF_ONLY = "only self-imports changed, which this axis ignores"


def _graph(*edges: str, isolated: str = "") -> nx.DiGraph:
    """`_graph("ab", "bc")` is a imports b imports c; one letter per module."""
    g = nx.DiGraph()
    g.add_nodes_from(isolated)
    g.add_edges_from((e[0], e[1]) for e in edges)
    return g


def _run(g: nx.DiGraph, add: str = "", remove: str = "") -> SimulateReport:
    return find_simulate(
        g,
        add=[(e[0], e[1]) for e in add.split()],
        remove=[(e[0], e[1]) for e in remove.split()],
    )


def _reasons(report: SimulateReport) -> dict[str, str]:
    return {u.axis: u.reason for u in report.unmoved_axes}


def test_a_delta_that_changes_no_edge_says_so_for_every_axis():
    reasons = _reasons(_run(_graph("ab"), add="ab"))
    assert reasons == dict.fromkeys(
        ["modularity", "acyclicity", "depth", "equality", "complexity"],
        "the delta changes no import edge of the graph",
    )


def test_nothing_simulated_gives_no_reason():
    report = find_simulate(_graph("ab"), add=[("a", "nope")], remove=[])
    assert report.applied.coverage == "none"
    assert report.unmoved_axes == ()


def test_complexity_cannot_be_moved_by_imports():
    reasons = _reasons(_run(_graph("ab", isolated="c"), add="bc"))
    assert reasons["complexity"] == (
        "it is computed from the branches inside functions, "
        "which adding or removing imports does not change"
    )


def test_a_movement_below_three_decimals_is_said_to_have_moved():
    """5000 modules, 2 newly in a cycle: acyclicity 1 -> 1 - 2/5000 = -0.0004."""
    g = nx.DiGraph()
    g.add_nodes_from(f"m{i}" for i in range(5000))
    g.add_edge("m0", "m1")
    report = find_simulate(g, add=[("m1", "m0")], remove=[])
    assert report.score_delta.acyclicity != 0
    assert _reasons(report)["acyclicity"] == "it did move, by -4.0e-04, which rounds to 0.000"


def test_no_module_in_a_cycle():
    reasons = _reasons(_run(_graph("ab", isolated="c"), add="bc"))
    assert reasons["acyclicity"] == "no module is in a cycle, before or after"


def test_same_modules_in_cycles():
    reasons = _reasons(_run(_graph("ab", "bc", "ca"), add="ac"))
    assert reasons["acyclicity"] == "the set of modules in cycles is the same before and after (3)"


def test_as_many_modules_in_cycles_but_others():
    reasons = _reasons(_run(_graph("ab", "ba", "cd"), add="dc", remove="ba"))
    assert reasons["acyclicity"] == (
        "2 module(s) are in cycles before and after, but not the same ones"
    )


def test_self_imports_are_ignored_by_three_axes():
    report = _run(_graph("ab", isolated="c"), add="cc")
    reasons = _reasons(report)
    assert "acyclicity" not in reasons  # c is now a one-module cycle: it moved
    assert {a: reasons[a] for a in ("modularity", "depth", "equality")} == dict.fromkeys(
        ["modularity", "depth", "equality"], SELF_ONLY
    )


def test_depth_zero_before_and_after():
    reasons = _reasons(_run(_graph("ab", "bc", "ca"), add="ac"))
    assert reasons["depth"] == "the longest import chain has 0 links, before and after"


def test_depth_removed_from_one_of_two_tied_chains():
    """a-b-c and d-e-f both have 2 links; cutting a-b leaves d-e-f."""
    reasons = _reasons(_run(_graph("ab", "bc", "de", "ef"), remove="ab"))
    assert reasons["depth"] == (
        "a removed import was on a longest chain, but the new graph still has a chain of 2 links"
    )


def test_depth_removed_off_the_longest_chain():
    reasons = _reasons(_run(_graph("ab", "bc", "de"), remove="de"))
    assert reasons["depth"] == "no removed import was on a longest chain (2 links)"


def test_depth_added_import_ties_the_longest_chain():
    reasons = _reasons(_run(_graph("ab", "bc", "de", isolated="f"), add="ef"))
    assert reasons["depth"] == (
        "an added import is on a chain of 2 links, as long as the longest and no longer"
    )


def test_depth_added_import_stays_short():
    reasons = _reasons(_run(_graph("ab", "bc", "cd", isolated="ef"), add="ef"))
    assert reasons["depth"] == (
        "the longest chain through an added import has 1 link, short of the longest (3)"
    )


def test_depth_added_import_inside_a_cycle():
    reasons = _reasons(_run(_graph("ab", "bc", "cd", "xy", "yz", "zx"), add="xz"))
    assert reasons["depth"] == (
        "every added import is inside a cycle, which depth counts as one step"
    )


def test_equality_same_count_per_module():
    """a imports c instead of b: a still imports one module."""
    reasons = _reasons(_run(_graph("ab", isolated="c"), add="ac", remove="ab"))
    assert reasons["equality"] == "every module imports as many other modules as it did before"


def test_equality_counts_swapped_between_modules():
    reasons = _reasons(_run(_graph("ab"), add="ba", remove="ab"))
    assert reasons["equality"] == (
        "import counts moved between modules, but the list of counts across modules is the same"
    )


def test_no_reason_is_invented_where_none_is_established():
    """Out-degrees (1, 0, 0) -> (2, 0, 0): Gini is 2/3 both times, by arithmetic alone."""
    report = _run(_graph("ab", isolated="c"), add="ac")
    assert report.score_delta.equality == 0
    assert "equality" not in _reasons(report)


def test_modularity_on_a_changed_graph_is_left_unexplained():
    """Retargeting a's one import leaves one edge among three modules: Q is unchanged."""
    report = _run(_graph("ab", isolated="c"), add="ac", remove="ab")
    assert report.score_delta.modularity == 0
    assert "modularity" not in _reasons(report)


def test_every_surface_carries_the_reason(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("import pkg.b\n")
    (pkg / "b.py").write_text("")
    reason = "the delta changes no import edge of the graph"
    runner = CliRunner()
    args = ["simulate", str(tmp_path), "--add", "pkg.a:pkg.b"]

    text = runner.invoke(main, args, catch_exceptions=False).output
    assert "# why an axis did not move:" in text
    assert f"  depth       {reason}" in text

    wire = json.loads(runner.invoke(main, [*args, "--format", "json"]).output)
    assert {"axis": "depth", "reason": reason} in wire["unmoved_axes"]

    mcp = run_simulate(
        tmp_path, add=[EdgeSpec.model_validate({"from": "pkg.a", "to": "pkg.b"})], remove=[]
    )
    assert {"axis": "depth", "reason": reason} in mcp.model_dump()["unmoved_axes"]
