"""Bumpy Road and Overall Code Complexity (PR #1714) against a model of the source.

Each case is a small statement tree. It is rendered to Python for archy, and the
expected counts are worked out from the tree by the rules pre-registered in
`docs/research/BUMPY_ROAD_PREREG.md` and `COMPLEX_METHOD_PREREG.md`, without
parsing anything.
"""

from __future__ import annotations

import ast
import math
from collections import Counter
from fractions import Fraction

import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs

from archy.health import file_findings
from archy.health_bumps import bumpy_road_bumps
from archy.health_cc import cs_cyclomatic, mean_complexity
from archy.health_walk import module_functions
from archy.smell_thresholds import SMELL_BUMPY, SMELL_OVERALL
from tests.hegel_support import hegel_test

LEAVES = (
    "pass",
    "ternary_assign",
    "ternary_call",
    "ternary_return",
    "boolop",
    "raise",
    "comprehension",
    "assert",
)
COMPOUND = ("if", "for", "while", "try", "with", "match", "def", "class")


def _block(tc: hegel.TestCase, level: int) -> list:
    return tc.draw(gs.lists(statements(level + 1), min_size=1, max_size=2))


def _maybe(tc: hegel.TestCase, level: int) -> list:
    return _block(tc, level) if tc.draw(gs.booleans()) else []


def _blocks(tc: hegel.TestCase, level: int, most: int) -> list[list]:
    return [_block(tc, level) for _ in range(tc.draw(gs.integers(1, most)))]


def _sized(tc: hegel.TestCase, level: int) -> tuple:
    return (tc.draw(gs.integers(2, 3)), tc.draw(gs.booleans()))


def _loop(tc: hegel.TestCase, level: int) -> tuple:
    return (_block(tc, level), _maybe(tc, level))


def _one_block(tc: hegel.TestCase, level: int) -> tuple:
    return (_block(tc, level),)


# The fields each kind of statement carries after its name.
FIELDS = {
    "if": lambda tc, level: (_blocks(tc, level, 3), _maybe(tc, level)),
    "for": _loop,
    "while": _loop,
    "try": lambda tc, level: (
        _block(tc, level),
        _blocks(tc, level, 2),
        _maybe(tc, level),
        _maybe(tc, level),
    ),
    "match": lambda tc, level: (_blocks(tc, level, 2),),
    "with": _one_block,
    "def": _one_block,
    "class": _one_block,
    "boolop": _sized,
    "comprehension": _sized,
}


@hegel.composite
def statements(tc: hegel.TestCase, level: int) -> tuple:
    kinds = LEAVES + (COMPOUND * 2 if level < 4 else ())
    kind = tc.draw(gs.sampled_from(kinds))
    return (kind, *FIELDS[kind](tc, level)) if kind in FIELDS else (kind,)


SIMPLE = {
    "pass": "pass",
    "ternary_assign": "v = 1 if x else 2",
    "ternary_call": "g() if x else h()",
    "ternary_return": "return 1 if x else 2",
    "raise": "raise ValueError",
    "assert": "assert x",
}
HEADERS = {"with": "with x:", "def": "def inner():", "class": "class Inner:"}


def render(body: list, pad: str = "    ") -> list[str]:
    return [line for stmt in body for line in _render_one(stmt, pad)]


def _part(pad: str, header: str, block: list) -> list[str]:
    return [f"{pad}{header}", *render(block, pad + "    ")]


def _optional(pad: str, header: str, block: list) -> list[str]:
    return _part(pad, header, block) if block else []


def _render_boolop(stmt: tuple, pad: str) -> list[str]:
    operator = " or " if stmt[2] else " and "
    return [f"{pad}v = " + operator.join(["x"] * stmt[1])]


def _render_comprehension(stmt: tuple, pad: str) -> list[str]:
    clauses = " ".join(f"for i{n} in x" for n in range(stmt[1]))
    return [f"{pad}v = [1 {clauses}{' if x' if stmt[2] else ''}]"]


def _render_if(stmt: tuple, pad: str) -> list[str]:
    out = _part(pad, "if x:", stmt[1][0])
    for arm in stmt[1][1:]:
        out += _part(pad, "elif x:", arm)
    return out + _optional(pad, "else:", stmt[2])


def _render_loop(stmt: tuple, pad: str) -> list[str]:
    header = "for i in x:" if stmt[0] == "for" else "while x:"
    return _part(pad, header, stmt[1]) + _optional(pad, "else:", stmt[2])


def _render_try(stmt: tuple, pad: str) -> list[str]:
    out = _part(pad, "try:", stmt[1])
    for handler in stmt[2]:
        out += _part(pad, "except ValueError:", handler)
    return out + _optional(pad, "else:", stmt[3]) + _optional(pad, "finally:", stmt[4])


def _render_match(stmt: tuple, pad: str) -> list[str]:
    out = [f"{pad}match x:"]
    for i, case in enumerate(stmt[1]):
        out += _part(pad + "    ", f"case {i}:", case)
    return out


RENDERERS = {
    "boolop": _render_boolop,
    "comprehension": _render_comprehension,
    "if": _render_if,
    "for": _render_loop,
    "while": _render_loop,
    "try": _render_try,
    "match": _render_match,
}


def _render_one(stmt: tuple, pad: str) -> list[str]:
    kind = stmt[0]
    if kind in SIMPLE:
        return [pad + SIMPLE[kind]]
    if kind in HEADERS:
        return _part(pad, HEADERS[kind], stmt[1])
    return RENDERERS[kind](stmt, pad)


def _children(stmt: tuple) -> list[list]:
    """Every block inside `stmt`."""
    kind = stmt[0]
    if kind == "if":
        return [*stmt[1], stmt[2]]
    if kind in ("for", "while"):
        return [stmt[1], stmt[2]]
    if kind == "try":
        return [stmt[1], *stmt[2], stmt[3], stmt[4]]
    if kind == "match":
        return stmt[1]
    return [stmt[1]] if kind in ("with", "def", "class") else []


def constructs(body: list) -> list[tuple]:
    """The nearest nesting constructs: if chains, loops, except clauses, ternaries."""
    found: list[tuple] = []
    for stmt in body:
        if stmt[0] in ("if", "for", "while"):
            found.append(stmt)
            continue
        if stmt[0] in ("ternary_assign", "ternary_call"):
            found.append(("flat",))
        if stmt[0] == "try":
            found += [("flat",) for _ in stmt[2]]
        for block in _children(stmt):
            found += constructs(block)
    return found


def _branches(node: tuple) -> list[list[tuple]]:
    if node[0] == "if":
        return [constructs(arm) for arm in [*node[1], *([node[2]] if node[2] else [])]]
    if node[0] in ("for", "while"):
        return [constructs(node[1] + node[2])]
    return [[]]


def score(node: tuple, level: int) -> int:
    total = 0
    for index, branch in enumerate(_branches(node)):
        split = sum(score(c, level + 1) for c in branch if any(_branches(c)))
        reaches_depth_two = bool(branch) or (index == 0 and level >= 1)
        total += split or int(reaches_depth_two)
    return total


def weight(body: list) -> int:
    """What the statements add to the cyclomatic count, nested functions included."""
    total = 0
    for stmt in body:
        kind = stmt[0]
        if kind == "if":
            total += len(stmt[1]) + bool(stmt[2])
        elif kind in ("for", "while", "raise"):
            total += 1
        elif kind == "try":
            total += len(stmt[2])
        elif kind == "boolop":
            total += stmt[1] - 1
        elif kind == "comprehension":
            total += stmt[1]
        total += sum(weight(block) for block in _children(stmt))
    return total


def _kinds(body: list):
    for stmt in body:
        yield stmt[0]
        for block in _children(stmt):
            yield from _kinds(block)


def test_bumps_and_cyclomatic_count_match_the_model() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=300)
    def run(tc: hegel.TestCase) -> None:
        body = tc.draw(gs.lists(statements(0), min_size=1, max_size=4))
        source = "\n".join(["def fn(x):", *render(body)]) + "\n"
        tc.note(source)
        fn = ast.parse(source).body[0]
        bumps = sum(score(c, 0) for c in constructs(body))
        assert bumpy_road_bumps(fn) == bumps
        assert cs_cyclomatic(fn) == 1 + weight(body)

        flagged = [f.value for f in file_findings(source).kept if f.smell == SMELL_BUMPY]
        assert flagged == ([bumps] if bumps >= 2 else [])

        seen.update(set(_kinds(body)))
        seen[f"bumps {min(bumps, 3)}"] += 1
        seen["split"] += any(
            any(_branches(c)) for node in constructs(body) for b in _branches(node) for c in b
        )

    run()
    wanted = {*LEAVES, *COMPOUND, "bumps 0", "bumps 1", "bumps 2", "bumps 3", "split"}
    assert wanted <= set(+seen), wanted - set(+seen)


def _module(counts: list[int], methods: int) -> str:
    """Functions of the given cyclomatic counts; the first `methods` sit in a class."""
    lines: list[str] = ["class C:"] if methods else []
    for i, count in enumerate(counts):
        pad = "    " if i < methods else ""
        # A nested function is part of its parent's count, not an eighth function.
        lines += [f"{pad}def f{i}(x):", f"{pad}    def inner():", f"{pad}        pass"]
        lines += [f"{pad}    if x:", f"{pad}        pass"] * (count - 1)
    return "\n".join(lines) + "\n"


def _shapes(counts: list[int]) -> set[str]:
    mean = Fraction(sum(counts), len(counts))
    reached = _measured_shapes(len(counts), mean) if len(counts) >= 7 else {}
    reached["too few, high mean"] = len(counts) < 7 and mean > 4
    return {shape for shape, hit in reached.items() if hit}


def _measured_shapes(functions: int, mean: Fraction) -> dict[str, bool]:
    return {
        "exactly seven": functions == 7 and mean > 4,
        "mean exactly four": mean == 4,
        "mean above": mean > 4,
        "mean below": mean < 4,
        "rounded up": mean > 4 and (mean * 100).denominator > 1,
    }


def test_overall_complexity_needs_seven_functions_and_a_mean_above_four() -> None:
    seen: set[str] = set()

    @hegel_test(test_cases=200)
    def run(tc: hegel.TestCase) -> None:
        counts = tc.draw(gs.lists(gs.sampled_from([3, 4, 4, 4, 5, 8]), min_size=5, max_size=9))
        source = _module(counts, tc.draw(gs.integers(0, len(counts))))
        tc.note(source)

        mean = Fraction(sum(counts), len(counts))
        measured = mean if len(counts) >= 7 else None
        functions = module_functions(ast.parse(source))
        assert mean_complexity([cs_cyclomatic(fn) for _, fn, _ in functions]) == (
            None if measured is None else pytest.approx(float(measured))
        )
        found = [f.value for f in file_findings(source).kept if f.smell == SMELL_OVERALL]
        # The value is rounded up to two decimals.
        flagged = measured is not None and measured > 4
        assert found == ([math.ceil(mean * 100) / 100] if flagged else [])
        seen.update(_shapes(counts))

    run()
    assert seen == {
        "too few, high mean",
        "exactly seven",
        "mean exactly four",
        "mean above",
        "mean below",
        "rounded up",
    }
