"""Property tests for reach, instability, edit risk, impact and affected."""

from __future__ import annotations

import tempfile
from collections import Counter
from pathlib import Path

import networkx as nx
import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs

from archy.affected import find_affected
from archy.graph import build_graph
from archy.impact import find_impact
from archy.instability import compute_instability
from archy.reach import compute_propagation_cost
from archy.risk import compute_edit_risk
from tests.hegel_analysis_oracles import (
    distances_to,
    instability,
    parent_edges,
    reach,
    sparse_digraphs,
)
from tests.hegel_support import Project, hegel_test, projects, to_digraph

ROOT = Path("/nonexistent-archy-hegel-root")

# Dotted names give implicit package edges; the rest give test classification.
NAMES = (
    "p",
    "p.a",
    "p.a.b",
    "p.c",
    "p.a.conftest",
    "p.a.test_x",
    "p.c_test",
    "p.tests",
    "p.tests.helper",
    "p.tests.conftest",
    "p.tests.test_y",
    "conftest",
)
PACKAGES = {"p", "p.a", "p.tests"}
NOT_A_TEST = ("conftest.py", "__init__.py")


def _file(name: str) -> Path:
    path = ROOT.joinpath(*name.split("."))
    return path / "__init__.py" if name in PACKAGES else path.with_suffix(".py")


@hegel_test(test_cases=150)
def _coupling(tc, seen: Counter[str]) -> None:
    nodes, edges = tc.draw(sparse_digraphs(max_nodes=6))
    graph = to_digraph(nodes, edges)
    externals = [f"x{i}" for i in range(tc.draw(gs.integers(0, 2)))]
    outward = []
    for external in externals:
        graph.add_node(external, external=True)
        outward += [(n, external) for n in nodes if tc.draw(gs.booleans())]
    graph.add_edges_from(outward)
    edge_set = set(edges)
    count = len(nodes)

    closure = reach(nodes, edge_set)
    dependents = {n: {n} | {m for m in nodes if n in closure[m]} for n in nodes}
    total, per_module = compute_propagation_cost(graph)
    assert per_module == {n: len(dependents[n]) / count for n in nodes}
    assert total == pytest.approx(sum(map(len, dependents.values())) / count**2)

    unstable = instability(nodes, edge_set)
    assert compute_instability(graph) == pytest.approx(unstable)

    expected_risk = {}
    for n in nodes if count > 1 else []:
        fan_in = len({u for u, v in edges if v == n and u != n}) / (count - 1)
        expected_risk[n] = (per_module[n] * fan_in * unstable[n]) ** (1 / 3)
    assert compute_edit_risk(graph) == pytest.approx(expected_risk)

    missing = [(u, v) for u in nodes for v in nodes if (u, v) not in edge_set]
    if missing:
        graph.add_edge(*tc.draw(gs.sampled_from(missing)))
        grown = compute_propagation_cost(graph)[1]
        assert all(grown[n] >= per_module[n] for n in nodes)
        seen["reach_grew"] += any(grown[n] > per_module[n] for n in nodes)
    seen["external"] += bool(outward)
    seen["risky"] += any(expected_risk.values())
    seen["single"] += count == 1
    seen["transitive"] += any(len(closure[n]) > len({v for u, v in edges if u == n}) for n in nodes)


def test_reach_instability_and_risk_match_their_definitions() -> None:
    seen: Counter[str] = Counter()
    _coupling(seen)
    assert set(+seen) == {"reach_grew", "external", "risky", "single", "transitive"}, seen


def test_propagation_cost_of_a_graph_with_no_internal_module_is_zero() -> None:
    graph = nx.DiGraph()
    graph.add_node("os", external=True)
    assert compute_propagation_cost(graph) == (0.0, {})


@hegel.composite
def dotted_graphs(tc: hegel.TestCase) -> tuple[list[str], set[tuple[str, str]]]:
    nodes = tc.draw(gs.lists(gs.sampled_from(NAMES), min_size=2, max_size=8, unique=True))
    pairs = [(u, v) for u in nodes for v in nodes if u != v]
    return nodes, set(tc.draw(gs.lists(gs.sampled_from(pairs), unique=True, max_size=9)))


def _path_graph(nodes: list[str], edges: set[tuple[str, str]]) -> nx.DiGraph:
    graph = to_digraph(nodes, sorted(edges))
    graph.add_node("os", external=True)
    for node in nodes:
        graph.nodes[node]["path"] = str(_file(node))
    for edge in graph.edges:
        graph.edges[edge]["lines"] = (1,)
    return graph


@hegel_test(test_cases=200)
def _impact(tc, seen: Counter[str]) -> None:
    nodes, edges = tc.draw(dotted_graphs())
    graph = _path_graph(nodes, edges)
    changed = set(tc.draw(gs.lists(gs.sampled_from(nodes), min_size=1, max_size=3, unique=True)))
    cap = tc.draw(gs.integers(-1, 3))
    everything = edges | parent_edges(nodes)
    distance = distances_to(changed, everything)
    impacted = set(distance) - changed

    missing = ROOT / "nope.py"
    got = find_impact(graph, [*map(_file, sorted(changed)), missing], max_chains=cap)
    assert got.changed == tuple(sorted(changed))
    assert got.unresolved == (str(missing),)
    assert got.impacted == tuple(sorted(impacted))
    assert got.propagation_cost == pytest.approx((len(changed) + len(impacted)) / len(nodes))

    ranked = sorted(impacted, key=lambda m: (distance[m], m))
    shown = ranked if cap < 0 else ranked[:cap]
    assert [c.impacted for c in got.chains] == shown
    assert got.chains_omitted == len(ranked) - len(shown)
    for chain in got.chains:
        assert chain.via[0] == chain.impacted
        assert chain.via[-1] == chain.changed
        assert chain.changed in changed
        assert len(chain.via) == distance[chain.impacted] + 1
        for hop, step in zip(chain.hops, zip(chain.via, chain.via[1:], strict=False), strict=True):
            assert (hop.source, hop.target) == step
            assert step in everything
            assert hop.implicit == (None if step in edges else "package_init")
            assert hop.lines == ((1,) if step in edges else ())
    seen["implicit"] += any(h.implicit for c in got.chains for h in c.hops)
    seen["long"] += any(len(c.via) > 2 for c in got.chains)
    seen["capped"] += got.chains_omitted > 0
    seen["uncapped"] += cap == -1 and len(ranked) > 0
    seen["several_changed"] += len(changed) > 1 and bool(impacted)


def test_impact_is_the_reverse_closure_with_shortest_chains() -> None:
    seen: Counter[str] = Counter()
    _impact(seen)
    wanted = {"implicit", "long", "capped", "uncapped", "several_changed"}
    assert set(+seen) == wanted, seen


def _is_test(name: str) -> bool:
    path = _file(name)
    return (
        path.name.startswith("test_")
        or path.name.endswith("_test.py")
        or "tests" in path.relative_to(ROOT).parts
    )


def _select(nodes: list[str], changed: set[str], impacted: set[str]) -> tuple[set[str], set[str]]:
    """(tests to run, other impacted modules), written from the documented rules."""
    tests = {m for m in impacted if _is_test(m)}
    modules = impacted - tests
    tests |= {
        m
        for m in changed
        if (_is_test(m) and _file(m).name != "__init__.py") or _file(m).name == "conftest.py"
    }
    for conftest in {m for m in tests | modules if _file(m).name == "conftest.py"}:
        tests.discard(conftest)
        modules.discard(conftest)
        tests |= {
            m
            for m in nodes
            if _is_test(m)
            and _file(m).name not in NOT_A_TEST
            and _file(m).is_relative_to(_file(conftest).parent)
        }
    return tests, modules


@hegel_test(test_cases=300)
def _affected(tc, seen: Counter[str]) -> None:
    nodes, edges = tc.draw(dotted_graphs())
    graph = _path_graph(nodes, edges)
    changed = set(tc.draw(gs.lists(gs.sampled_from(nodes), min_size=1, max_size=3, unique=True)))
    depth = tc.draw(gs.sampled_from([None, 1, 2, 3]))
    distance = distances_to(changed, edges | parent_edges(nodes))
    everything = set(distance) - changed
    within = {m for m in everything if depth is None or distance[m] <= depth}
    tests, modules = _select(nodes, changed, within)
    all_tests, all_modules = _select(nodes, changed, everything)

    got = find_affected(graph, list(map(_file, sorted(changed))), project_root=ROOT, depth=depth)
    assert got.changed == tuple(sorted(changed))
    assert got.impacted_tests == tuple(sorted(tests))
    assert got.impacted_modules == tuple(sorted(modules))
    assert got.tests_beyond_depth == len(all_tests - tests)
    assert got.modules_beyond_depth == len(all_modules - modules)
    assert not got.nothing_resolved
    seen["cut"] += bool(got.tests_beyond_depth or got.modules_beyond_depth)
    seen["conftest"] += any(_file(m).name == "conftest.py" for m in changed | within)
    seen["changed_test"] += bool(tests & changed)
    seen["test_by_import"] += bool(tests & within)
    seen["whole_suite"] += got.whole_suite_reason is not None
    # The reason is given exactly when one changed conftest serves every test file.
    suite = {m for m in nodes if _is_test(m) and _file(m).name not in NOT_A_TEST}
    covers_all = bool(suite) and any(
        all(_file(t).is_relative_to(_file(m).parent) for t in suite)
        for m in changed
        if _file(m).name == "conftest.py"
    )
    assert (got.whole_suite_reason is not None) == covers_all
    seen["partial_conftest"] += not covers_all and any(
        _file(m).name == "conftest.py" for m in changed
    )
    seen["plain_module"] += bool(modules)


def test_affected_splits_the_reverse_closure_into_tests_and_modules() -> None:
    seen: Counter[str] = Counter()
    _affected(seen)
    wanted = {
        "cut",
        "conftest",
        "changed_test",
        "test_by_import",
        "whole_suite",
        "plain_module",
        "partial_conftest",
    }
    assert set(+seen) == wanted, seen


def test_affected_refuses_a_depth_below_one() -> None:
    with pytest.raises(ValueError, match="depth"):
        find_affected(to_digraph(["p"], []), [], project_root=ROOT, depth=0)


@hegel_test(test_cases=40)
def _built_project(tc, seen: Counter[str]) -> None:
    project: Project = tc.draw(projects(min_modules=2, max_modules=5))
    edges = {
        (module, statement.target)
        for module, statements in project.statements.items()
        for statement in statements
        if statement.form != "external"
    }
    target = tc.draw(gs.sampled_from(project.modules))
    expected = set(distances_to({target}, edges)) - {target}
    with tempfile.TemporaryDirectory() as tmp:
        root = project.write(Path(tmp).resolve())
        graph = build_graph(root)
        changed = root / "app" / f"{target.rpartition('.')[2]}.py"
        impacted = find_impact(graph, [changed]).impacted
        affected = find_affected(graph, [changed], project_root=root)
    assert set(impacted) == expected
    assert set(affected.impacted_modules) == expected
    seen["transitive"] += bool(expected - {u for u, v in edges if v == target})
    seen["none"] += not expected


def test_impact_on_a_built_project_follows_the_written_imports() -> None:
    seen: Counter[str] = Counter()
    _built_project(seen)
    assert seen["transitive"] > 0 and seen["none"] > 0, seen
