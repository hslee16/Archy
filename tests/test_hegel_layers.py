"""Layer rules (globs, forbid, required, SDP, coverage) against reference rules.

Each reference is written from the documented rule: a glob is matched segment by
segment, a violation is a forbidden (layer, layer) edge, reach is a plain
search over imports plus "a submodule imports its parent packages", and
instability is Martin's Ce / (Ce + Ca) computed in exact fractions.
"""

from __future__ import annotations

import keyword
from collections import Counter
from fractions import Fraction
from itertools import product
from pathlib import Path

import networkx as nx
import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs

from archy.layers_check import (
    compute_coverage,
    find_reach_violations,
    find_sdp_violations,
    find_violations,
)
from archy.layers_match import match_layer
from archy.layers_models import (
    ForbidRule,
    LayerConfig,
    LayerConfigError,
    LayerSpec,
    RequiredRule,
)
from archy.layers_patterns import validate_pattern
from tests.hegel_support import hegel_test

# `xcore` ends in `core`: a floating pattern must not match across a segment boundary.
SEGMENTS = ("app", "core", "svc", "xcore")
EXTERNALS = ("requests", "sqlalchemy")


def qualnames(tc: hegel.TestCase, max_depth: int = 4) -> str:
    return ".".join(tc.draw(gs.lists(gs.sampled_from(SEGMENTS), min_size=1, max_size=max_depth)))


def patterns(tc: hegel.TestCase, shapes: Counter[str]) -> str:
    body = tc.draw(gs.lists(gs.sampled_from((*SEGMENTS, "*", "**")), max_size=3))
    if tc.draw(gs.integers(0, 4)) == 0:
        shapes["floating"] += 1
        return ".".join(["**", tc.draw(gs.sampled_from(SEGMENTS)), *body])
    return ".".join([tc.draw(gs.sampled_from(SEGMENTS)), *body])


def glob_matches(pattern: str, name: str) -> bool:
    """`**` is zero or more whole segments, `*` exactly one, anything else itself."""

    def step(want: list[str], have: list[str]) -> bool:
        if not want:
            return not have
        if want[0] == "**":
            return any(step(want[1:], have[i:]) for i in range(len(have) + 1))
        return bool(have) and want[0] in ("*", have[0]) and step(want[1:], have[1:])

    return step(pattern.split("."), name.split("."))


def reference_layers(name: str, layers: tuple[LayerSpec, ...]) -> list[str]:
    return [layer.name for layer in layers if any(glob_matches(p, name) for p in layer.patterns)]


def test_match_layer_matches_the_segment_rule() -> None:
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=400)
    def run(tc: hegel.TestCase) -> None:
        layers = tuple(
            LayerSpec(name=f"l{i}", patterns=tuple(patterns(tc, shapes) for _ in range(2)))
            for i in range(tc.draw(gs.integers(1, 2)))
        )
        name = qualnames(tc)
        expected = reference_layers(name, layers)
        shapes[f"matches_{len(expected)}"] += 1
        if len(expected) > 1:
            with pytest.raises(LayerConfigError, match="multiple layers"):
                match_layer(name, layers)
        else:
            assert match_layer(name, layers) == (expected[0] if expected else None)

    run()
    assert all(shapes[k] for k in ("floating", "matches_0", "matches_1", "matches_2")), shapes


def package_segment(segment: str) -> bool:
    return segment.isidentifier() and not keyword.iskeyword(segment)


def inner_segment(segment: str) -> bool:
    return segment in ("*", "**") or package_segment(segment)


def reference_pattern_ok(pattern: str, floating_allowed: bool) -> bool:
    segments = pattern.split(".")
    if floating_allowed and len(segments) > 1:
        segments = segments[1:] if segments[0] == "**" else segments
    return package_segment(segments[0]) and all(map(inner_segment, segments[1:]))


def test_pattern_validation_matches_the_grammar() -> None:
    shapes: Counter[str] = Counter()
    pieces = ("app", "a_1", "*", "**", "", "1a", "class", "a*", "a-b", "***", "match")

    @hegel_test(test_cases=300)
    def run(tc: hegel.TestCase) -> None:
        pattern = ".".join(tc.draw(gs.lists(gs.sampled_from(pieces), min_size=1, max_size=3)))
        floating_allowed = tc.draw(gs.booleans())
        ok = reference_pattern_ok(pattern, floating_allowed)
        shapes[f"ok_{ok}"] += 1
        shapes["floating_ok"] += ok and pattern.startswith("**.")
        try:
            validate_pattern(pattern, "p", Path("archy.yaml"), allow_floating=floating_allowed)
            accepted = True
        except LayerConfigError:
            accepted = False
        assert accepted == ok, (pattern, floating_allowed)

    run()
    assert all(shapes[k] for k in ("ok_True", "ok_False", "floating_ok")), shapes


@hegel.composite
def import_graphs(tc: hegel.TestCase) -> nx.DiGraph:
    """Dotted internal modules, a few external nodes, and random import edges."""
    drawn = {qualnames(tc, 3) for _ in range(tc.draw(gs.integers(2, 6)))}
    if tc.draw(gs.booleans()):  # with every parent package present
        drawn |= {name.rsplit(".", i)[0] for name in drawn for i in range(name.count(".") + 1)}
    internal = sorted(drawn)
    density = tc.draw(gs.sampled_from((2, 8)))
    external = tc.draw(gs.lists(gs.sampled_from(EXTERNALS), max_size=2, unique=True))
    graph = nx.DiGraph()
    graph.add_nodes_from(internal, external=False)
    graph.add_nodes_from(external, external=True)
    for source in internal:
        for target in [*internal, *external]:
            if tc.draw(gs.integers(0, density)) == 0:
                graph.add_edge(source, target, lines=(len(target),))
    return graph


def draw_owned(tc: hegel.TestCase) -> dict[str, list[str]]:
    """Which layer owns which top-level name, and in what shape."""
    owners = ["l0", "l1", "l2", None]
    owned: dict[str, list[str]] = {}
    for top in (*SEGMENTS, *EXTERNALS):
        owner = tc.draw(gs.sampled_from(owners))
        if owner is None:
            continue
        shape = tc.draw(gs.sampled_from(("{}.**", "{}", "{}.*.**", "**.{}.**")))
        if top in EXTERNALS:
            shape = "{}.**"
        owned.setdefault(owner, []).append(shape.format(top))
    return owned


@hegel.composite
def configs(tc: hegel.TestCase) -> LayerConfig:
    """One to three layers, each owning whole top-level names or a floating one."""
    owned = draw_owned(tc)
    layers = tuple(LayerSpec(name=n, patterns=tuple(p)) for n, p in sorted(owned.items()))
    names = [layer.name for layer in layers]
    pairs = list(product(names, names))
    forbid = tc.draw(gs.lists(gs.sampled_from(pairs), max_size=4, unique=True)) if pairs else []
    rules = tuple(ForbidRule(from_layer=a, to_layer=b) for a, b in forbid)
    return LayerConfig(layers=layers, forbid=rules)


def modules_of(graph: nx.DiGraph, *, external: bool) -> list[str]:
    return [n for n, ext in graph.nodes(data="external") if ext == external]


def declared_roots(config: LayerConfig) -> tuple[bool, set[str]]:
    """Whether a pattern floats, and the top-level names that coverage is scoped to.

    A floating pattern names none, and then everything is in scope.
    """
    written = [p for spec in config.layers for p in spec.patterns]
    floating = any(p.startswith("**.") for p in written)
    return floating, set() if floating else {p.split(".")[0] for p in written}


class Reference:
    """Violations and coverage as the documented rules give them."""

    def __init__(self, graph: nx.DiGraph, config: LayerConfig, matched: dict) -> None:
        self.graph = graph
        self.config = config
        self.layer = {n: (m or [None])[0] for n, m in matched.items()}
        self.forbidden = {(r.from_layer, r.to_layer) for r in config.forbid}
        self.internal = modules_of(graph, external=False)
        self.external = [n for n in graph if n not in self.internal]
        self.floating, roots = declared_roots(config)
        self.inside = [n for n in self.internal if in_roots(n, roots)]

    def violations(self) -> list[tuple]:
        layer = self.layer
        return sorted(
            (layer[u], layer[v], u, v, (len(v),))
            for u, v in self.graph.edges
            if (layer[u], layer[v]) in self.forbidden
        )

    def layered(self, u: str, v: str) -> bool:
        return self.layer[u] is not None and self.layer[v] is not None

    def external_governed(self, u: str, v: str) -> bool:
        return u in self.inside and v in self.external and self.layered(u, v)

    def coverage(self) -> tuple:
        unlayered = tuple(sorted(n for n in self.inside if self.layer[n] is None))
        return (*self.module_counts(), *self.edge_counts(), unlayered, self.layer_sizes())

    def module_counts(self) -> tuple:
        ruled = {name for pair in self.forbidden for name in pair}
        return (
            len(self.inside),
            len(self.internal) - len(self.inside),
            sum(self.layer[n] is not None for n in self.inside),
            sum(self.layer[n] in ruled for n in self.inside),
        )

    def edge_counts(self) -> tuple:
        inner = [(u, v) for u, v in self.graph.edges if u in self.inside and v in self.inside]
        return (
            len(inner),
            sum(self.layered(u, v) for u, v in inner),
            sum(self.external_governed(u, v) for u, v in self.graph.edges),
        )

    def layer_sizes(self) -> dict[str, int]:
        scoped = [*self.inside, *self.external]
        return {s.name: sum(self.layer[n] == s.name for n in scoped) for s in self.config.layers}


def in_roots(module: str, roots: set[str]) -> bool:
    return not roots or module.split(".")[0] in roots


def external_only_forbid_source(graph: nx.DiGraph, config: LayerConfig) -> bool:
    """The independent form of the config refusal: external matches, no internal one."""
    by_name = {layer.name: layer for layer in config.layers}
    external = set(modules_of(graph, external=True))
    internal = set(modules_of(graph, external=False))
    for rule in config.forbid:
        layer = by_name[rule.from_layer]
        matched = {n for n in graph if any(glob_matches(p, n) for p in layer.patterns)}
        if matched & external and not matched & internal:
            return True
    return False


def found_violations(graph: nx.DiGraph, config: LayerConfig) -> list[tuple]:
    return [
        (v.rule.from_layer, v.rule.to_layer, v.source, v.target, v.lines)
        for v in find_violations(graph, config)
    ]


def found_coverage(coverage) -> tuple:
    return (
        coverage.modules_total,
        coverage.modules_outside_declared_roots,
        coverage.modules_matched,
        coverage.modules_in_ruled_layer,
        coverage.edges_total,
        coverage.edges_governed,
        coverage.external_edges_governed,
        coverage.unlayered_modules,
        dict(coverage.layer_sizes),
    )


def assert_reached(shapes: Counter[str], wanted: str) -> None:
    assert all(shapes[k] for k in wanted.split()), shapes


def check_forbid_and_coverage(tc: hegel.TestCase, shapes: Counter[str]) -> None:
    graph = tc.draw(import_graphs())
    config = tc.draw(configs())
    matched = {n: reference_layers(n, config.layers) for n in graph}
    # Overlapping layers are refused, which the glob test above covers.
    tc.assume(all(len(m) < 2 for m in matched.values()))
    reference = Reference(graph, config, matched)
    expected = reference.violations()
    if external_only_forbid_source(graph, config):
        shapes["external_source_refused"] += 1
        with pytest.raises(LayerConfigError, match="cannot be a source"):
            find_violations(graph, config)
    else:
        assert found_violations(graph, config) == expected

    shapes["floating"] += reference.floating
    coverage = compute_coverage(graph, config)
    assert found_coverage(coverage) == reference.coverage()

    shapes["violations"] += bool(expected)
    shapes["clean"] += not expected
    shapes["outside_roots"] += len(reference.inside) < len(reference.internal)
    shapes["external_governed"] += coverage.external_edges_governed > 0
    shapes["unlayered"] += bool(coverage.unlayered_modules)
    shapes["ruled_below_matched"] += coverage.modules_in_ruled_layer < coverage.modules_matched


def test_forbid_violations_and_coverage_match_the_reference() -> None:
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=150)
    def run(tc: hegel.TestCase) -> None:
        check_forbid_and_coverage(tc, shapes)

    run()
    assert_reached(
        shapes,
        "violations clean outside_roots external_governed unlayered ruled_below_matched floating "
        "external_source_refused",
    )


def parents(node: str, internal: list[str]) -> list[str]:
    parts = node.split(".")
    return [p for i in range(1, len(parts)) if (p := ".".join(parts[:i])) in internal]


def reaches(graph: nx.DiGraph, targets: set[str], start: str, with_parents: bool) -> bool:
    internal = modules_of(graph, external=False)
    seen = {start}
    frontier = [start]
    while frontier:
        node = frontier.pop()
        if node in targets:
            return True
        following = list(graph.successors(node))
        if with_parents and node in internal:
            following += parents(node, internal)
        frontier += [n for n in following if n not in seen]
        seen.update(following)
    return False


def check_required_reach(tc: hegel.TestCase, shapes: Counter[str]) -> None:
    graph = tc.draw(import_graphs())
    internal = modules_of(graph, external=False)
    source = tc.draw(gs.sampled_from(("app.**", "core.**", "svc", "**.core.**")))
    goal = tc.draw(gs.sampled_from(("app.**", "core.**", "svc.*", "requests.**")))
    config = LayerConfig(
        layers=(), forbid=(), required=(RequiredRule(source=source, must_reach=goal),)
    )
    targets = {n for n in graph if glob_matches(goal, n)}
    sources = sorted(n for n in internal if glob_matches(source, n))

    found = [v.module for v in find_reach_violations(graph, config)]
    if not targets or not sources:
        shapes["dead_target" if not targets else "dead_source"] += 1
        assert found == [None]
        return
    expected = [n for n in sources if not reaches(graph, targets, n, True)]
    assert found == expected
    shapes["failing"] += bool(expected)
    shapes["passing"] += not expected
    shapes["only_through_init"] += any(only_through_init(graph, targets, n) for n in sources)


def only_through_init(graph: nx.DiGraph, targets: set[str], start: str) -> bool:
    return reaches(graph, targets, start, True) and not reaches(graph, targets, start, False)


def test_required_reach_matches_a_plain_search() -> None:
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=200)
    def run(tc: hegel.TestCase) -> None:
        check_required_reach(tc, shapes)

    run()
    assert_reached(shapes, "dead_target dead_source failing passing only_through_init")


def exact_instability(graph: nx.DiGraph, internal: set[str], node: str) -> Fraction:
    out = sum(v in internal and v != node for v in graph.successors(node))
    into = sum(u != node for u in graph.predecessors(node))
    return Fraction(out, out + into) if out + into else Fraction(0)


def draw_self_loops(tc: hegel.TestCase, graph: nx.DiGraph, shapes: Counter[str]) -> None:
    for node in modules_of(graph, external=False):
        if tc.draw(gs.integers(0, 3)) == 0:
            graph.add_edge(node, node, lines=(1,))
            shapes["self_loop"] += 1


def assert_violations(violations, expected: list, value: dict[str, Fraction]) -> None:
    assert [(v.source, v.target) for v in violations] == expected
    for violation in violations:
        assert violation.source_instability == float(value[violation.source])
        assert violation.target_instability == float(value[violation.target])


def check_sdp(tc: hegel.TestCase, shapes: Counter[str]) -> None:
    graph = tc.draw(import_graphs())
    draw_self_loops(tc, graph, shapes)
    percent = tc.draw(gs.sampled_from((0, 10, 20, 25, 30, 50, 70)))
    tolerance, exact = percent / 100, Fraction(percent, 100)
    internal = set(modules_of(graph, external=False))
    value = {n: exact_instability(graph, internal, n) for n in graph}
    between_modules = list(graph.subgraph(internal).edges)

    expected = sorted((u, v) for u, v in between_modules if value[v] > value[u] + exact)
    assert_violations(find_sdp_violations(graph, tolerance=tolerance), expected, value)
    shapes["violating"] += bool(expected)
    shapes["tolerated"] += tolerance > 0 and any(
        0 < value[v] - value[u] <= exact for u, v in between_modules
    )


def test_sdp_violations_match_exact_instability() -> None:
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=200)
    def run(tc: hegel.TestCase) -> None:
        check_sdp(tc, shapes)

    run()
    assert_reached(shapes, "self_loop violating tolerated")


def test_sdp_tolerance_admits_an_exact_tie() -> None:
    """I(s) = 7/10 and I(t) = 4/5, so I(t) is not above I(s) + 0.1.

    In floating point 0.7 + 0.1 is 0.7999999999999999, below 0.8.
    """
    graph = nx.DiGraph()
    graph.add_edge("s", "t")
    graph.add_edges_from(("s", f"out{i}") for i in range(6))  # s: 7 out, 3 in
    graph.add_edges_from((f"in{i}", "s") for i in range(3))
    graph.add_edges_from(("t", f"leaf{i}") for i in range(4))  # t: 4 out, 1 in
    nx.set_node_attributes(graph, False, "external")
    flagged = {(v.source, v.target) for v in find_sdp_violations(graph, tolerance=0.1)}
    assert ("s", "t") not in flagged


def draw_boundary_pair(tc: hegel.TestCase) -> tuple[nx.DiGraph, Fraction]:
    """An edge s -> t with drawn neighbours, and the exact I(t) - I(s)."""
    graph = nx.DiGraph([("s", "t")])
    total_s = tc.draw(gs.sampled_from((2, 4, 5, 10, 20)))
    out_s = tc.draw(gs.integers(1, total_s - 1))
    total_t = tc.draw(gs.sampled_from((2, 4, 5, 10, 20)))
    out_t = tc.draw(gs.integers(1, total_t - 1))
    graph.add_edges_from(("s", f"os{i}") for i in range(out_s - 1))
    graph.add_edges_from((f"is{i}", "s") for i in range(total_s - out_s))
    graph.add_edges_from(("t", f"ot{i}") for i in range(out_t))
    graph.add_edges_from((f"it{i}", "t") for i in range(total_t - out_t - 1))
    nx.set_node_attributes(graph, False, "external")
    return graph, Fraction(out_t, total_t) - Fraction(out_s, total_s)


def check_sdp_boundary(tc: hegel.TestCase, shapes: Counter[str]) -> None:
    graph, gap = draw_boundary_pair(tc)
    percent = min(100, max(0, int(gap * 100) + tc.draw(gs.integers(-1, 1))))

    found = find_sdp_violations(graph, tolerance=percent / 100)
    flagged = {(v.source, v.target) for v in found}

    assert (("s", "t") in flagged) is (gap > Fraction(percent, 100))
    shapes["tie"] += percent > 0 and gap == Fraction(percent, 100)
    shapes["flagged"] += ("s", "t") in flagged


def test_sdp_tolerance_boundary_is_exact() -> None:
    """Totals that divide 100, so `I(t) - I(s)` is a whole percent the tolerance can equal."""
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=200)
    def run(tc: hegel.TestCase) -> None:
        check_sdp_boundary(tc, shapes)

    run()
    assert_reached(shapes, "tie flagged")
