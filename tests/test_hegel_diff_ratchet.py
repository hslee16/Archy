"""Property tests for snapshot, diff, the strict ratchet and simulate."""

from __future__ import annotations

import tempfile
from collections import Counter
from collections.abc import Sequence
from itertools import product
from pathlib import Path

import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs

from archy.cycles import find_cycles
from archy.diff import compute_diff, read_snapshot, take_snapshot, write_snapshot
from archy.ratchet import RulesFingerprint, evaluate_strict, weakened_rules
from archy.simulate import find_simulate
from tests.hegel_analysis_oracles import (
    cyclic_components,
    instability,
    longest_chain,
    parent_edges,
    reach,
)
from tests.hegel_support import hegel_test, to_digraph

# Layer `a` must not import `b`; layer `b` must not import `c`; `a.m0` has a package.
MODULES = ("a.m0", "a.m1", "b.m0", "b.m1", "c.m0", "c")
FORBID = (("a", "b"), ("b", "c"))
CONFIG = """\
layers:
  a:
    modules: ["a.**"]
  b:
    modules: ["b.**"]
  c:
    modules: ["c.**"]
forbid:
  - from: a
    to: b
  - from: b
    to: c
sdp:
  enabled: true
required:
  - source: a.**
    must_reach: c.**
  - source: b.**
    must_reach: c
"""


@hegel.composite
def layered_graphs(tc: hegel.TestCase) -> tuple[list[str], set[tuple[str, str]]]:
    nodes = tc.draw(gs.lists(gs.sampled_from(MODULES), min_size=2, max_size=6, unique=True))
    pairs = [(u, v) for u in nodes for v in nodes]
    return nodes, set(tc.draw(gs.lists(gs.sampled_from(pairs), unique=True, max_size=10)))


def _graph(nodes: list[str], edges: set[tuple[str, str]]):
    graph = to_digraph(nodes, sorted(edges))
    for edge in graph.edges:
        graph.edges[edge].update(kinds=("import",), lines=(1,))
    return graph


def _required(nodes: list[str], edges: set[tuple[str, str]]) -> set[tuple[str, str | None]]:
    """The `required` findings: a dead rule is `(must_reach, None)`."""
    layer = {n: n.split(".")[0] for n in nodes}
    closure = reach(nodes, edges | parent_edges(nodes))
    required: set[tuple[str, str | None]] = set()
    for source_layer, matches in (("a", lambda n: n.split(".")[0] == "c"), ("b", "c".__eq__)):
        must = "c.**" if source_layer == "a" else "c"
        targets = {n for n in nodes if matches(n)}
        sources = [n for n in nodes if layer[n] == source_layer]
        required |= _unmet(must, sources, targets, closure)
    return required


def _unmet(
    must: str, sources: list[str], targets: set[str], closure: dict[str, set]
) -> set[tuple[str, str | None]]:
    if not targets or not sources:
        return {(must, None)}
    return {(must, n) for n in sources if not closure[n] & targets}


def _violations(nodes: list[str], edges: set[tuple[str, str]]) -> set[tuple[str, str]]:
    layer = {n: n.split(".")[0] for n in nodes}
    return {(u, v) for u, v in edges if (layer[u], layer[v]) in FORBID}


def _findings(nodes: list[str], edges: set[tuple[str, str]]) -> dict[str, set]:
    """Every finding `CONFIG` should produce, keyed by what identifies it."""
    unstable = instability(nodes, edges)
    return {
        "cycles": set(cyclic_components(nodes, edges)),
        "violations": _violations(nodes, edges),
        "sdp": {(u, v) for u, v in edges if unstable[v] > unstable[u]},
        "required": _required(nodes, edges),
    }


def _keys(report_side: str, diff) -> dict[str, set]:
    if report_side == "grown":
        return {"cycles": {frozenset(c.modules) for c in diff.cycles.grown}}
    return {
        "cycles": {frozenset(c.modules) for c in getattr(diff.cycles, report_side)},
        "violations": {(v.source, v.target) for v in getattr(diff.violations, report_side)},
        "sdp": {(v.source, v.target) for v in getattr(diff.sdp_violations, report_side)},
        "required": {
            (v.rule.must_reach, v.module) for v in getattr(diff.required_violations, report_side)
        },
    }


def _assert_resolved(diff, old: dict[str, set], new: dict[str, set], kind: str, gone: set) -> None:
    """`gone` left the set. A cycle now inside a larger new one grew instead (#1560)."""
    grown = set()
    if kind == "cycles":
        grown = {c for c in gone if any(c < other for other in new[kind] - old[kind])}
        assert _keys("grown", diff)[kind] == grown
    assert _keys("resolved", diff)[kind] == gone - grown, kind


def _assert_sets(diff, old: dict[str, set], new: dict[str, set], dead_now: set) -> None:
    for kind in old:
        resolved = old[kind] - new[kind]
        if kind == "required":
            resolved = {(must, m) for must, m in resolved if must not in dead_now}
        assert _keys("added", diff)[kind] == new[kind] - old[kind], kind
        _assert_resolved(diff, old, new, kind, resolved)


def _assert_score_delta(diff, before, after) -> None:
    for axis in ("overall", "modularity", "acyclicity", "depth", "equality", "complexity"):
        assert getattr(diff.score_delta, axis) == pytest.approx(
            getattr(after.score, axis) - getattr(before.score, axis)
        )


def _assert_same_keys(left, right, kinds: Sequence[str]) -> None:
    for kind in kinds:
        assert _keys("added", left)[kind] == _keys("added", right)[kind], kind
        assert _keys("resolved", left)[kind] == _keys("resolved", right)[kind], kind


def _assert_round_trip(diff, read, before, after) -> None:
    """What is written and read back finds nothing new against its own source."""
    assert read.score == before.score and read.modules == before.modules
    again = compute_diff(read, before)
    assert not any(_keys("added", again).values()) and not any(_keys("resolved", again).values())
    assert again.score_delta is not None and set(again.score_delta.model_dump().values()) == {0.0}
    reread = compute_diff(read, after)
    assert _keys("added", reread) == _keys("added", diff)
    assert _keys("resolved", reread) == _keys("resolved", diff)


def _assert_findings_only(diff, findings_only, after) -> None:
    lean = compute_diff(findings_only, after)
    assert findings_only.score is None and lean.score_delta is None
    _assert_same_keys(lean, diff, ("cycles", "violations", "required"))
    assert not _keys("added", lean)["sdp"] and not _keys("resolved", lean)["sdp"]


@hegel_test(test_cases=80)
def _diff(tc, seen: Counter[str]) -> None:
    nodes_a, edges_a = tc.draw(layered_graphs())
    nodes_b, edges_b = tc.draw(layered_graphs())
    with tempfile.TemporaryDirectory() as tmp:
        config = Path(tmp) / "archy.yaml"
        config.write_text(CONFIG)
        before = take_snapshot(_graph(nodes_a, edges_a), config, call_weighted=False)
        after = take_snapshot(_graph(nodes_b, edges_b), config, call_weighted=False)
        full, small = Path(tmp) / "full.json", Path(tmp) / "findings.json"
        write_snapshot(before, full)
        write_snapshot(before, small, findings_only=True)
        read, findings_only = read_snapshot(full), read_snapshot(small)
    assert read is not None and findings_only is not None
    old, new = _findings(nodes_a, edges_a), _findings(nodes_b, edges_b)
    diff = compute_diff(before, after)
    assert before.modules == tuple(sorted(nodes_a))
    dead_now = {must for must, module in new["required"] if module is None}
    _assert_sets(diff, old, new, dead_now)
    _assert_score_delta(diff, before, after)
    _assert_round_trip(diff, read, before, after)
    _assert_findings_only(diff, findings_only, after)

    seen.update(f"added_{k}" for k, v in _keys("added", diff).items() if v)
    seen.update(f"resolved_{k}" for k, v in _keys("resolved", diff).items() if v)
    seen["grown"] += bool(diff.cycles.grown)
    seen["dead_rule"] += bool(dead_now)


def test_diff_is_the_set_difference_of_findings_and_survives_the_file() -> None:
    seen: Counter[str] = Counter()
    _diff(seen)
    wanted = {f"{side}_{k}" for side in ("added", "resolved") for k in _findings([], set())}
    assert wanted | {"dead_rule", "grown"} <= set(+seen), seen


def _draw_current(
    tc: hegel.TestCase, mode: str, nodes_a: list[str], edges_a: set[tuple[str, str]]
) -> tuple[list[str], set[tuple[str, str]]]:
    if mode == "other":
        return tc.draw(layered_graphs())
    pool = sorted(edges_a) if mode == "shrunk" else [(u, v) for u in nodes_a for v in nodes_a]
    drawn = tc.draw(gs.lists(gs.sampled_from(pool), unique=True)) if pool else []
    edges_b = set(drawn) if mode == "shrunk" else edges_a | set(drawn)
    return nodes_a, edges_b


def _strict_verdict(nodes_a, edges_a, nodes_b, edges_b):
    with tempfile.TemporaryDirectory() as tmp:
        config = Path(tmp) / "archy.yaml"
        config.write_text(CONFIG)
        before = take_snapshot(_graph(nodes_a, edges_a), config, call_weighted=False)
        after = take_snapshot(_graph(nodes_b, edges_b), config, call_weighted=False)
    return evaluate_strict(
        baseline_label="base",
        baseline_modules=before.modules,
        baseline_cycles=before.cycles,
        baseline_violations=before.violations,
        current_cycles=find_cycles(_graph(nodes_b, edges_b)),
        current_violations=after.violations,
        module_paths={n: f"{n}.py" for n in nodes_b},
        ungoverned=(),
        regenerate="x",
    )


def _edges_within(edges: set, components: list) -> set:
    return {(u, v) for u, v in edges for c in components if u in c and v in c}


def _is_carried(cycle: frozenset, nodes_a: list[str], old_cycles: list, old_inside: set) -> bool:
    known = cycle & set(nodes_a)
    if len(cycle) == 1:
        return (min(cycle), min(cycle)) in old_inside
    return bool(known) and any(known <= old for old in old_cycles)


def _in_one_old_cycle(u: str, v: str, old_cycles: list) -> bool:
    return any(u in old and v in old for old in old_cycles)


def _assert_cycle_finding(finding, inside: set, closing: set) -> None:
    assert [(e.source, e.target) for e in finding.edges] == sorted(closing or inside)
    assert all(e.locations == (f"{e.source}.py:1",) for e in finding.edges)


def _assert_cycle_findings(
    seen: Counter[str], got_cycles: dict, edges_b: set, old: tuple[list, set]
) -> None:
    old_cycles, old_inside = old
    for members, finding in got_cycles.items():
        inside = _edges_within(edges_b, [members])
        closing = {
            (u, v) for u, v in inside - old_inside if not _in_one_old_cycle(u, v, old_cycles)
        }
        _assert_cycle_finding(finding, inside, closing)
        seen["closing_is_a_subset"] += bool(closing) and closing != inside


@hegel_test(test_cases=200)
def _ratchet(tc, seen: Counter[str]) -> None:
    nodes_a, edges_a = tc.draw(layered_graphs())
    mode = tc.draw(gs.sampled_from(["other", "shrunk", "grown"]))
    nodes_b, edges_b = _draw_current(tc, mode, nodes_a, edges_a)
    verdict = _strict_verdict(nodes_a, edges_a, nodes_b, edges_b)
    old_cycles = cyclic_components(nodes_a, edges_a)
    old_inside = _edges_within(edges_a, old_cycles)
    cycles_b = cyclic_components(nodes_b, edges_b)
    new_cycles = [c for c in cycles_b if not _is_carried(c, nodes_a, old_cycles, old_inside)]
    carried = len(cycles_b) - len(new_cycles)
    old_violations = _violations(nodes_a, edges_a)
    violations = _violations(nodes_b, edges_b)
    got_cycles = {frozenset(f.modules): f for f in verdict.findings if f.kind == "cycle"}
    assert set(got_cycles) == set(new_cycles)
    assert {f.modules for f in verdict.findings if f.kind == "violation"} == (
        violations - old_violations
    )
    assert verdict.carried_cycles == carried
    assert verdict.carried_violations == len(violations & old_violations)
    assert verdict.passed == (not new_cycles and not violations - old_violations)
    assert verdict.refused is None
    _assert_cycle_findings(seen, got_cycles, edges_b, (old_cycles, old_inside))
    if mode == "shrunk":
        # Deleting imports can never fail the ratchet.
        assert verdict.passed, verdict.reason
        seen["shrunk_split"] += carried > 0 and set(old_cycles) != set(cycles_b)
    seen["new_cycle"] += bool(new_cycles)
    seen["carried_cycle"] += carried > 0
    seen["new_violation"] += bool(violations - old_violations)
    seen["carried_violation"] += bool(violations & old_violations)


def test_strict_fails_exactly_on_cycles_and_violations_the_baseline_lacks() -> None:
    seen: Counter[str] = Counter()
    _ratchet(seen)
    wanted = {"new_cycle", "carried_cycle", "new_violation", "carried_violation"}
    assert wanted | {"closing_is_a_subset", "shrunk_split"} <= set(+seen), seen


def test_strict_refuses_a_baseline_it_cannot_judge() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        config = Path(tmp) / "archy.yaml"
        config.write_text(CONFIG)
        snap = take_snapshot(_graph(["a.m0", "b.m0"], {("a.m0", "b.m0")}), config)

    def verdict(modules, ungoverned):
        return evaluate_strict(
            baseline_label="base",
            baseline_modules=modules,
            baseline_cycles=(),
            baseline_violations=snap.violations,
            current_cycles=(),
            current_violations=(),
            module_paths={},
            ungoverned=ungoverned,
            regenerate="x",
        )

    for modules, ungoverned in (((), ()), (snap.modules, None), (snap.modules, snap.violations)):
        refused = verdict(modules, ungoverned)
        assert refused.refused is not None and not refused.passed
    assert verdict(snap.modules, ()).passed


SEGMENTS = ("x", "y", "z")
UNIVERSE = [".".join(p) for n in range(1, 5) for p in product(SEGMENTS, repeat=n)]


def _matches(pattern: Sequence[str], name: Sequence[str]) -> bool:
    """`*` is one segment and `**` any number, including none."""
    if not pattern:
        return not name
    if pattern[0] == "**":
        return any(_matches(pattern[1:], name[i:]) for i in range(len(name) + 1))
    return bool(name) and pattern[0] in ("*", name[0]) and _matches(pattern[1:], name[1:])


@hegel.composite
def patterns(tc: hegel.TestCase) -> str:
    rest = tc.draw(gs.lists(gs.sampled_from(["x", "y", "*", "**"]), max_size=2))
    return ".".join([tc.draw(gs.sampled_from(["x", "y"])), *rest])


@hegel_test(test_cases=300)
def _covers(tc, seen: Counter[str]) -> None:
    old, new = tc.draw(patterns()), tc.draw(patterns())
    baseline = RulesFingerprint.canonical(layers=[("l", [old])])
    current = RulesFingerprint.canonical(layers=[("l", [new])])
    narrowed = bool(weakened_rules(baseline, current, since="base"))
    lost = [
        n
        for n in UNIVERSE
        if _matches(old.split("."), n.split(".")) and not _matches(new.split("."), n.split("."))
    ]
    # Sound and complete: every pattern starts with a literal and has at most two
    # more segments, so four segments are enough to witness a lost name.
    assert narrowed == bool(lost), (old, new, lost[:3])
    seen["narrowed"] += narrowed
    seen["covered_but_different"] += not narrowed and old != new


def test_a_layer_pattern_counts_as_narrowed_only_when_it_loses_a_name() -> None:
    seen: Counter[str] = Counter()
    _covers(seen)
    assert seen["narrowed"] > 0 and seen["covered_but_different"] > 0, seen


@hegel.composite
def fingerprints(tc: hegel.TestCase) -> dict[str, list]:
    some = lambda items: tc.draw(gs.lists(gs.sampled_from(items), unique=True))  # noqa: E731
    return {
        "forbid": some([("a", "b"), ("b", "c")]),
        "layers": some([("a", ("x.**",)), ("b", ("y.**",))]),
        "required": some([("x.**", "y", None), ("**", "y", None), ("@entrypoints", "y", "x.**")]),
        "exclude": some(["build", "docs"]),
        "roots": some(["src", "lib"]),
    }


def _assert_drop_and_add(seen, rule: tuple[str, object], spec: dict, changes: tuple) -> None:
    (field, item), (dropped, added) = rule, changes
    if field == "exclude":
        # Excluding a directory weakens the gate; dropping an exclusion does not.
        assert dropped == () and added == (f"exclude {item} added since s",)
        return
    assert added == ()
    # `**` still obliges everything `x.**` did.
    covered = _still_covered(field, item, spec)
    assert len(dropped) == (0 if covered else 1), (item, dropped)
    seen["covered"] += covered


def _still_covered(field: str, item, spec: dict) -> bool:
    narrow = field == "required" and item == ("x.**", "y", None)
    return narrow and ("**", "y", None) in spec[field]


@hegel_test(test_cases=100)
def _rules(tc, seen: Counter[str]) -> None:
    spec = tc.draw(fingerprints())
    base = RulesFingerprint.canonical(**spec)
    assert weakened_rules(base, base, since="s") == ()
    field = tc.draw(gs.sampled_from(sorted(spec)))
    if not spec[field]:
        return
    item = tc.draw(gs.sampled_from(spec[field]))
    fewer = RulesFingerprint.canonical(**{**spec, field: [i for i in spec[field] if i != item]})
    dropped = weakened_rules(base, fewer, since="s")
    added = weakened_rules(fewer, base, since="s")
    _assert_drop_and_add(seen, (field, item), spec, (dropped, added))
    seen[field] += 1


def test_removing_a_rule_is_a_weakening_and_adding_one_is_not() -> None:
    seen: Counter[str] = Counter()
    _rules(seen)
    wanted = {"forbid", "layers", "required", "exclude", "roots", "covered"}
    assert set(+seen) == wanted, seen


def _draw_edits(tc: hegel.TestCase, nodes: list[str], edges: set) -> tuple[list, list]:
    specs = gs.lists(
        gs.tuples(gs.sampled_from([*nodes, "nope"]), gs.sampled_from(nodes)), max_size=4
    )
    add, remove = tc.draw(specs), tc.draw(specs)
    if edges and tc.draw(gs.booleans()):
        remove = [*remove, tc.draw(gs.sampled_from(sorted(edges)))]
    return add, remove


def _pairs(refs) -> list[tuple[str, str]]:
    return [(r.source, r.target) for r in refs]


def _known(edits: list) -> list:
    return [p for p in dict.fromkeys(edits) if "nope" not in p]


def _without(pairs: list, conflicts: set) -> list:
    return [p for p in pairs if p not in conflicts]


def _expected_coverage(missing: bool, answered: bool) -> str:
    if not missing:
        return "complete"
    return "partial" if answered else "none"


def _assert_applied(applied, add: list, remove: list, edges: set) -> tuple[list, list, set, str]:
    """Check what was applied, and return what was added, removed, refused and covered."""
    known_add, known_remove = _known(add), _known(remove)
    conflicts = set(known_add) & set(known_remove)
    added = [p for p in _without(known_add, conflicts) if p not in edges]
    removed = [p for p in _without(known_remove, conflicts) if p in edges]

    assert _pairs(applied.added_edges) == added
    assert _pairs(applied.removed_edges) == removed
    assert _pairs(applied.no_op_adds) == [p for p in _without(known_add, conflicts) if p in edges]
    assert _pairs(applied.no_op_removes) == [
        p for p in _without(known_remove, conflicts) if p not in edges
    ]
    assert len(applied.rejected) == len(conflicts)
    unknown = [p for p in [*add, *remove] if "nope" in p]
    assert applied.unresolved == (("nope",) if unknown else ())
    missing = bool(unknown or conflicts)
    answered = bool(set(known_add + known_remove) - conflicts)
    coverage = _expected_coverage(missing, answered)
    assert applied.coverage == coverage
    return added, removed, conflicts, coverage


def _tangle(nodes: list[str], edges: set) -> float:
    return sum(len(c) for c in cyclic_components(nodes, edges)) / len(nodes)


def _cost(nodes: list[str], edges: set) -> float:
    closure = reach(nodes, edges)
    return sum(len(closure[n] | {n}) for n in nodes) / len(nodes) ** 2


def _depth_score(nodes: list[str], edges: set) -> float:
    return 1 / (1 + longest_chain(nodes, edges) / 8)


def _assert_deltas(report, nodes: list[str], edges: set, result: set) -> None:
    assert report.score_delta.acyclicity == pytest.approx(
        _tangle(nodes, edges) - _tangle(nodes, result)
    )
    assert report.score_delta.depth == pytest.approx(
        _depth_score(nodes, result) - _depth_score(nodes, edges)
    )
    assert report.propagation_cost.before == pytest.approx(_cost(nodes, edges))
    assert report.propagation_cost.after == pytest.approx(_cost(nodes, result))
    assert report.propagation_cost.delta == pytest.approx(
        _cost(nodes, result) - _cost(nodes, edges)
    )


def _closing_edges(nodes: list[str], edges: set, result: set, added: list) -> set:
    with_new = reach(nodes, result)
    without = reach(nodes, edges & result)

    def was_looped(u, v):
        return v in without[u] and u in without[v]

    return {(u, v) for u, v in added if u != v and u in with_new[v] and not was_looped(u, v)}


@hegel_test(test_cases=100)
def _simulate(tc, seen: Counter[str]) -> None:
    nodes, edges = tc.draw(layered_graphs())
    add, remove = _draw_edits(tc, nodes, edges)
    graph = _graph(nodes, edges)
    if not add and not remove:
        with pytest.raises(ValueError):
            find_simulate(graph, add=add, remove=remove)
        return
    with tempfile.TemporaryDirectory() as tmp:
        config = Path(tmp) / "archy.yaml"
        config.write_text(CONFIG)
        report = find_simulate(graph, add=add, remove=remove, config_path=config)
    assert set(graph.edges) == edges

    added, removed, conflicts, coverage = _assert_applied(report.applied, add, remove, edges)

    result = (edges | set(added)) - set(removed)
    old, new = _findings(nodes, edges), _findings(nodes, result)
    for kind in ("cycles", "violations", "sdp"):
        assert _keys("added", report)[kind] == new[kind] - old[kind], kind
        _assert_resolved(report, old, new, kind, old[kind] - new[kind])
    _assert_deltas(report, nodes, edges, result)

    closing = _closing_edges(nodes, edges, result, added)
    assert set(_pairs(report.new_back_edges)) == closing

    seen["added"] += bool(added)
    seen["removed"] += bool(removed)
    seen["closing"] += bool(closing)
    seen.update([coverage])
    seen["conflict"] += bool(conflicts)


def test_simulate_reports_what_the_edited_graph_would_report() -> None:
    seen: Counter[str] = Counter()
    _simulate(seen)
    wanted = {"added", "removed", "closing", "complete", "partial", "none", "conflict"}
    assert wanted <= set(+seen), seen
