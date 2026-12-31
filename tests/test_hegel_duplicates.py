"""Property tests for duplicate-function detection.

Exact and renamed clones: each generated function is rendered from a structure (a
tuple of statement kinds and operators) with its own names and literals, so the
structure is the oracle for which functions must be grouped. Near-miss clones: a
brute force over every pair, with exact fraction arithmetic, is the oracle for the
size prefilter and the clustering.
"""

from __future__ import annotations

import tempfile
from collections import Counter
from fractions import Fraction
from functools import partial
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

pytest.importorskip("hegel")

import hegel.generators as gs

from archy.complexity import extract_token_bags
from archy.duplicates import _pairs_in_band, compute_duplicates, compute_near_duplicates
from archy.graph import discover_modules
from archy.parser import parse_file
from tests.hegel_support import hegel_test

KINDS = ("assign", "augment", "if", "for", "return", "call")
OPS = ("+", "-", "*")

Statement = tuple[str, str]


def _statements() -> gs.Generator[Statement]:
    return gs.tuples(gs.sampled_from(KINDS), gs.sampled_from(OPS))


def _lines(statement: Statement, name: str, number: int) -> list[str]:
    kind, op = statement
    v = f"{name}_v"
    if kind == "assign":
        return [f"{v} = {v} {op} {number}"]
    if kind == "augment":
        return [f"{v} {op}= {number}"]
    if kind == "if":
        return [f"if {v} {op} {number}:", f"    {v} = {number}"]
    if kind == "for":
        return [f"for {name}_i in {v}:", f"    {v} = {name}_i {op} {number}"]
    if kind == "return":
        return [f"return {v} {op} {number}"]
    return [f"{name}_call({v} {op} {number})"]


def _function(tc, structure: tuple[Statement, ...], name: str, *, method: bool) -> list[str]:
    """The source of one instance: fresh identifiers and literals, the same structure."""
    local = tc.draw(gs.sampled_from(("a", "bb", "count", "é")))
    body = []
    for statement in structure:
        if tc.draw(gs.integers(0, 4)) == 0:
            body.append(f"# {local} note")
        body += _lines(statement, local, tc.draw(gs.integers(0, 999)))
    lines = [f"def {name}({'self, ' if method else ''}{local}_v):"]
    if tc.draw(gs.integers(0, 4)) == 0:
        lines.insert(0, "@decorate")
    lines += [f"    {line}" for line in body]
    if not method:
        return lines
    return [f"class C_{name}:", *(f"    {line}" for line in lines)]


def _write_modules(root: Path, sources: list[list[str]]) -> None:
    (root / "app").mkdir()
    (root / "app" / "__init__.py").write_text("")
    for i, blocks in enumerate(sources):
        (root / "app" / f"m{i}.py").write_text("".join(f"{block}\n\n\n" for block in blocks))


def _parsed(root: Path):
    modules = discover_modules(root)
    return modules, {m.qualname: parse_file(m.path) for m in modules}


def _assert_reached(seen: Counter[str], *shapes: str) -> None:
    for shape in shapes:
        assert seen[shape], (shape, seen)


def _draw_structures(tc) -> tuple[list[tuple[Statement, ...]], tuple[Statement, ...]]:
    """Distinct structures, and a sibling differing from the first in one operator only."""
    structures = tc.draw(
        gs.lists(
            gs.lists(_statements(), min_size=1, max_size=4).map(tuple),
            min_size=1,
            max_size=3,
            unique=True,
        )
    )
    kind, op = structures[0][0]
    sibling = (
        (kind, tc.draw(gs.sampled_from([o for o in OPS if o != op]))),
        *structures[0][1:],
    )
    if sibling not in structures:
        structures.append(sibling)
    return structures, sibling


def _draw_instances(tc, structures: list) -> tuple[list[list[str]], dict]:
    """The sources of two modules, and which functions share each structure."""
    sources: list[list[str]] = [[], []]
    expected: dict[tuple[Statement, ...], set[tuple[str, str]]] = {}
    for number in range(tc.draw(gs.integers(2, 6))):
        structure = tc.draw(gs.sampled_from(structures))
        module = tc.draw(gs.integers(0, 1))
        method = tc.draw(gs.booleans())
        name = f"f{number}"
        sources[module].append("\n".join(_function(tc, structure, name, method=method)))
        qualified = f"C_{name}.{name}" if method else name
        expected.setdefault(structure, set()).add((f"app.m{module}", qualified))
    return sources, expected


def _assert_ranked(groups) -> None:
    for group in groups:
        assert group.member_count == len(group.members)
        assert group.redundancy == group.size * (len(group.members) - 1)
    assert [g.redundancy for g in groups] == sorted((g.redundancy for g in groups), reverse=True)


def _assert_floor(tc, seen: Counter[str], detect, groups) -> None:
    """The size floor only removes groups, and removes exactly the small ones."""
    # At and beside the real group sizes, where an off-by-one shows.
    near_sizes = sorted({max(1, g.size + d) for g in groups for d in (-1, 0, 1)})
    floor = tc.draw(gs.sampled_from(near_sizes or [1]))
    floored = detect(min_size=floor)
    assert floored == [g for g in groups if g.size >= floor]
    seen["cut_by_size"] += len(floored) < len(groups)
    seen["kept_at_size"] += any(g.size == floor for g in floored)


def _check_exact_clones(tc, seen: Counter[str]) -> None:
    structures, sibling = _draw_structures(tc)
    sources, expected = _draw_instances(tc, structures)
    min_members = tc.draw(gs.integers(2, 3))
    with tempfile.TemporaryDirectory() as tmp:
        _write_modules(Path(tmp), sources)
        parsed = _parsed(Path(tmp))
        detect = partial(compute_duplicates, *parsed, min_members=min_members)
        groups = detect(min_size=1)
        got = {frozenset((m.module, m.qualified_name) for m in g.members) for g in groups}
        assert got == {frozenset(v) for v in expected.values() if len(v) >= min_members}
        _assert_ranked(groups)
        _assert_floor(tc, seen, detect, groups)
    seen["operator_only_pair"] += structures[0] in expected and sibling in expected
    seen["below_min_members"] += any(len(v) < min_members for v in expected.values())
    seen["several_groups"] += len(got) > 1
    seen["three_members"] += any(len(g) > 2 for g in got)


def test_renamed_copies_group_together_and_different_structures_do_not() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=60)
    def run(tc) -> None:
        _check_exact_clones(tc, seen)

    run()
    _assert_reached(
        seen,
        "cut_by_size",
        "kept_at_size",
        "below_min_members",
        "several_groups",
        "three_members",
        "operator_only_pair",
    )


def _similarity(a: Counter[str], b: Counter[str]) -> Fraction:
    return Fraction((a & b).total(), (a | b).total())


def _components(edges: list[tuple[str, str]]) -> list[set[str]]:
    groups: list[set[str]] = []
    for a, b in edges:
        joined = {a, b}
        for group in [g for g in groups if g & joined]:
            joined |= group
            groups.remove(group)
        groups.append(joined)
    return groups


def _draw_variant(tc, bases: list) -> tuple[Statement, ...]:
    """One of `bases` with up to two statements inserted or removed."""
    structure = list(tc.draw(gs.sampled_from(bases)))
    for _ in range(tc.draw(gs.integers(0, 2))):
        at = tc.draw(gs.integers(0, len(structure) - 1))
        if tc.draw(gs.booleans()) or len(structure) == 1:
            structure.insert(at, tc.draw(_statements()))
        else:
            del structure[at]
    return tuple(structure)


def _candidates(functions) -> dict[str, list[str]]:
    """One candidate per shape, mapped to every function that has that shape."""
    by_shape: dict[str, list[str]] = {}
    for f in functions:
        by_shape.setdefault(f.shape_hash, []).append(f.qualified_name)
    return {names[0]: names for names in by_shape.values()}


def _clusters(singles: list[str], bags: dict, floor: Fraction) -> dict[frozenset, float]:
    """Each connected cluster over the floor, with the similarity of its two
    least alike members, linked or not (#1913)."""
    edges = [(a, b) for a, b in combinations(singles, 2) if _similarity(bags[a], bags[b]) >= floor]
    return {
        frozenset(group): float(
            min(_similarity(bags[a], bags[b]) for a, b in combinations(group, 2))
        )
        for group in _components(edges)
    }


def _with_copies(clusters: dict[frozenset, float], shapes: dict) -> dict[frozenset, float]:
    """Each cluster of shapes as the functions it stands for."""
    return {
        frozenset(name for one in group for name in shapes[one]): weakest
        for group, weakest in clusters.items()
    }


def _is_chain(expected: dict, bags: dict, floor: Fraction) -> bool:
    """Whether some cluster holds two members that are below the floor to each other."""
    return any(
        _similarity(bags[a], bags[b]) < floor
        for group in expected
        for a, b in combinations(group, 2)
    )


def _check_near_misses(seen: Counter[str], root: Path, written: int, percent: int) -> None:
    floor = Fraction(percent, 100)
    modules, results = _parsed(root)
    bags_by_line = extract_token_bags((root / "app" / "m0.py").read_bytes())
    functions = results["app.m0"].functions
    bags = {f.qualified_name: bags_by_line[f.line] for f in functions}
    shapes = _candidates(functions)
    found = compute_near_duplicates(modules, results, min_size=1, min_similarity=percent / 100)
    assert not found.truncated
    got = {frozenset(m.qualified_name for m in g.members): g.similarity for g in found.groups}
    between_shapes = _clusters(sorted(shapes), bags, floor)
    expected = _with_copies(between_shapes, shapes)
    assert got == expected
    seen["copies_listed"] += sum(map(len, expected)) > sum(map(len, between_shapes))
    seen["no_group"] += not expected
    seen["chain"] += _is_chain(between_shapes, bags, floor)
    seen["two_groups"] += len(expected) > 1


def test_near_miss_clusters_match_a_brute_force_over_all_pairs() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=60)
    def run(tc) -> None:
        bases = tc.draw(
            gs.lists(gs.lists(_statements(), min_size=1, max_size=6), min_size=2, max_size=2)
        )
        sources: list[list[str]] = [[]]
        names = []
        for number in range(tc.draw(gs.integers(2, 6))):
            structure = _draw_variant(tc, bases)
            names.append(f"f{number}")
            sources[0].append("\n".join(_function(tc, structure, names[-1], method=False)))
        percent = tc.draw(gs.sampled_from((28, 50, 56, 70, 80, 85, 90, 95)))
        with tempfile.TemporaryDirectory() as tmp:
            _write_modules(Path(tmp), sources)
            _check_near_misses(seen, Path(tmp), len(names), percent)

    run()
    _assert_reached(seen, "copies_listed", "no_group", "chain", "two_groups")


def test_a_pair_exactly_on_the_similarity_floor_is_reported(tmp_path: Path) -> None:
    short = "def f(a):\n    return a, a\n"
    long = "def g(a):\n    a, a, a, a\n    a, a, a, a, a\n    return a, a\n"
    _write_modules(tmp_path, [[short, long]])
    modules, results = _parsed(tmp_path)
    bags = extract_token_bags((tmp_path / "app" / "m0.py").read_bytes())
    small, large = (bags[f.line] for f in results["app.m0"].functions)
    if (small.total(), large.total(), _similarity(small, large)) != (7, 25, Fraction(7, 25)):
        raise RuntimeError(f"fixture drifted: {small.total()}, {large.total()}")
    found = compute_near_duplicates(modules, results, min_size=1, min_similarity=0.28)
    assert [g.member_count for g in found.groups] == [2]


def test_the_size_band_keeps_every_pair_that_can_reach_the_floor() -> None:
    """Exact fractions are the oracle; sizes are drawn on and beside the floor."""
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=200)
    def run(tc) -> None:
        percent = tc.draw(gs.integers(1, 100))
        floor = Fraction(percent, 100)
        scale = tc.draw(gs.integers(1, 40))
        on_floor = [floor.numerator * scale, floor.denominator * scale]
        sizes = sorted(on_floor + tc.draw(gs.lists(gs.integers(1, 500), max_size=4)))
        items = [SimpleNamespace(fn=SimpleNamespace(size=size)) for size in sizes]

        got = set(_pairs_in_band(cast("list", items), percent / 100))

        assert got == {
            (i, j)
            for i, j in combinations(range(len(sizes)), 2)
            if Fraction(sizes[i], sizes[j]) >= floor
        }
        seen["rounds_past"] += on_floor[1] > on_floor[0] / (percent / 100)
        seen["out_of_band"] += len(got) < len(sizes) * (len(sizes) - 1) // 2

    run()
    assert seen["rounds_past"] and seen["out_of_band"], seen
