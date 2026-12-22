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


def reference_pattern_ok(pattern: str, floating_allowed: bool) -> bool:
    def package(segment: str) -> bool:
        return segment.isidentifier() and not keyword.iskeyword(segment)

    segments = pattern.split(".")
    if floating_allowed and segments[0] == "**" and len(segments) > 1:
        segments = segments[1:]
    return package(segments[0]) and all(s in ("*", "**") or package(s) for s in segments[1:])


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


@hegel.composite
def configs(tc: hegel.TestCase) -> LayerConfig:
    """One to three layers, each owning whole top-level names or a floating one."""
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
    layers = tuple(LayerSpec(name=n, patterns=tuple(p)) for n, p in sorted(owned.items()))
    names = [layer.name for layer in layers]
    pairs = [(a, b) for a in names for b in names]
    forbid = tc.draw(gs.lists(gs.sampled_from(pairs), max_size=4, unique=True)) if pairs else []
    rules = tuple(ForbidRule(from_layer=a, to_layer=b) for a, b in forbid)
    return LayerConfig(layers=layers, forbid=rules)


def test_forbid_violations_and_coverage_match_the_reference() -> None:
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=150)
    def run(tc: hegel.TestCase) -> None:
        graph = tc.draw(import_graphs())
        config = tc.draw(configs())
        matched = {n: reference_layers(n, config.layers) for n in graph}
        # Overlapping layers are refused, which the glob test above covers.
        tc.assume(all(len(m) < 2 for m in matched.values()))
        layer = {n: (m or [None])[0] for n, m in matched.items()}
        forbidden = {(r.from_layer, r.to_layer) for r in config.forbid}
        expected = sorted(
            (layer[u], layer[v], u, v, (len(v),))
            for u, v in graph.edges
            if (layer[u], layer[v]) in forbidden
        )
        actual = [
            (v.rule.from_layer, v.rule.to_layer, v.source, v.target, v.lines)
            for v in find_violations(graph, config)
        ]
        assert actual == expected

        internal = [n for n, external in graph.nodes(data="external") if not external]
        external = [n for n in graph if n not in internal]
        # Coverage is scoped to the top-level names the patterns mention.
        # A floating pattern names none, and then everything is in scope.
        written = [p for spec in config.layers for p in spec.patterns]
        floating = any(p.startswith("**.") for p in written)
        roots = set() if floating else {p.split(".")[0] for p in written}
        shapes["floating"] += floating
        inside = [n for n in internal if not roots or n.split(".")[0] in roots]
        ruled = {name for pair in forbidden for name in pair}
        inner = [(u, v) for u, v in graph.edges if u in inside and v in inside]
        coverage = compute_coverage(graph, config)
        assert (
            coverage.modules_total,
            coverage.modules_outside_declared_roots,
            coverage.modules_matched,
            coverage.modules_in_ruled_layer,
            coverage.edges_total,
            coverage.edges_governed,
            coverage.external_edges_governed,
            coverage.unlayered_modules,
            dict(coverage.layer_sizes),
        ) == (
            len(inside),
            len(internal) - len(inside),
            sum(layer[n] is not None for n in inside),
            sum(layer[n] in ruled for n in inside),
            len(inner),
            sum(layer[u] is not None and layer[v] is not None for u, v in inner),
            sum(
                u in inside and layer[u] is not None and v in external and layer[v] is not None
                for u, v in graph.edges
            ),
            tuple(sorted(n for n in inside if layer[n] is None)),
            {
                spec.name: sum(layer[n] == spec.name for n in [*inside, *external])
                for spec in config.layers
            },
        )

        shapes["violations"] += bool(expected)
        shapes["clean"] += not expected
        shapes["outside_roots"] += len(inside) < len(internal)
        shapes["external_governed"] += coverage.external_edges_governed > 0
        shapes["unlayered"] += bool(coverage.unlayered_modules)
        shapes["ruled_below_matched"] += coverage.modules_in_ruled_layer < coverage.modules_matched

    run()
    wanted = (
        "violations clean outside_roots external_governed unlayered ruled_below_matched floating"
    )
    assert all(shapes[k] for k in wanted.split()), shapes


def test_required_reach_matches_a_plain_search() -> None:
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=200)
    def run(tc: hegel.TestCase) -> None:
        graph = tc.draw(import_graphs())
        internal = [n for n, external in graph.nodes(data="external") if not external]
        source = tc.draw(gs.sampled_from(("app.**", "core.**", "svc", "**.core.**")))
        goal = tc.draw(gs.sampled_from(("app.**", "core.**", "svc.*", "requests.**")))
        config = LayerConfig(
            layers=(), forbid=(), required=(RequiredRule(source=source, must_reach=goal),)
        )
        targets = {n for n in graph if glob_matches(goal, n)}
        sources = sorted(n for n in internal if glob_matches(source, n))

        def parents(node: str) -> list[str]:
            parts = node.split(".")
            return [p for i in range(1, len(parts)) if (p := ".".join(parts[:i])) in internal]

        def reaches(start: str, with_parents: bool) -> bool:
            seen = {start}
            frontier = [start]
            while frontier:
                node = frontier.pop()
                if node in targets:
                    return True
                following = list(graph.successors(node))
                if with_parents and node in internal:
                    following += parents(node)
                frontier += [n for n in following if n not in seen]
                seen.update(following)
            return False

        violations = find_reach_violations(graph, config)
        if not targets or not sources:
            shapes["dead_target" if not targets else "dead_source"] += 1
            assert [v.module for v in violations] == [None]
            return
        expected = [n for n in sources if not reaches(n, True)]
        assert [v.module for v in violations] == expected
        shapes["failing"] += bool(expected)
        shapes["passing"] += not expected
        shapes["only_through_init"] += any(
            reaches(n, True) and not reaches(n, False) for n in sources
        )

    run()
    wanted = "dead_target dead_source failing passing only_through_init"
    assert all(shapes[k] for k in wanted.split()), shapes


def test_sdp_violations_match_exact_instability() -> None:
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=200)
    def run(tc: hegel.TestCase) -> None:
        graph = tc.draw(import_graphs())
        for node, external in list(graph.nodes(data="external")):
            if not external and tc.draw(gs.integers(0, 3)) == 0:
                graph.add_edge(node, node, lines=(1,))
                shapes["self_loop"] += 1
        # Dyadic tolerances, so an exact tie is also a tie in floating point.
        tolerance = tc.draw(gs.sampled_from((0.0, 0.25, 0.5)))
        internal = {n for n, external in graph.nodes(data="external") if not external}

        def instability(node: str) -> Fraction:
            out = sum(v in internal and v != node for v in graph.successors(node))
            into = sum(u != node for u in graph.predecessors(node))
            return Fraction(out, out + into) if out + into else Fraction(0)

        expected = sorted(
            (u, v)
            for u, v in graph.edges
            if u in internal
            and v in internal
            and instability(v) > instability(u) + Fraction(tolerance)
        )
        violations = find_sdp_violations(graph, tolerance=tolerance)
        assert [(v.source, v.target) for v in violations] == expected
        for violation in violations:
            assert violation.source_instability == float(instability(violation.source))
            assert violation.target_instability == float(instability(violation.target))
        shapes["violating"] += bool(expected)
        shapes["tolerated"] += tolerance > 0 and any(
            u in internal and v in internal and 0 < instability(v) - instability(u) <= tolerance
            for u, v in graph.edges
        )

    run()
    assert all(shapes[k] for k in ("self_loop", "violating", "tolerated")), shapes


@pytest.mark.xfail(strict=True, reason="bug: SDP tolerance compares floats, so an exact tie fails")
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
