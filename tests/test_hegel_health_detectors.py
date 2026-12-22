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


@hegel.composite
def statements(tc: hegel.TestCase, level: int) -> tuple:
    kinds = LEAVES + (COMPOUND * 2 if level < 4 else ())
    kind = tc.draw(gs.sampled_from(kinds))

    def block() -> list:
        return tc.draw(gs.lists(statements(level + 1), min_size=1, max_size=2))

    def maybe() -> list:
        return block() if tc.draw(gs.booleans()) else []

    if kind == "if":
        arms = [block() for _ in range(tc.draw(gs.integers(1, 3)))]
        return (kind, arms, maybe())
    if kind in ("for", "while"):
        return (kind, block(), maybe())
    if kind == "try":
        handlers = [block() for _ in range(tc.draw(gs.integers(1, 2)))]
        return (kind, block(), handlers, maybe(), maybe())
    if kind == "match":
        return (kind, [block() for _ in range(tc.draw(gs.integers(1, 2)))])
    if kind in ("with", "def", "class"):
        return (kind, block())
    if kind in ("boolop", "comprehension"):
        return (kind, tc.draw(gs.integers(2, 3)), tc.draw(gs.booleans()))
    return (kind,)


def render(body: list, pad: str = "    ") -> list[str]:
    lines: list[str] = []
    for stmt in body:
        lines += _render_one(stmt, pad)
    return lines


def _render_one(stmt: tuple, pad: str) -> list[str]:
    kind, deeper = stmt[0], pad + "    "

    def part(header: str, block: list) -> list[str]:
        return [f"{pad}{header}", *render(block, deeper)]

    simple = {
        "pass": "pass",
        "ternary_assign": "v = 1 if x else 2",
        "ternary_call": "g() if x else h()",
        "ternary_return": "return 1 if x else 2",
        "raise": "raise ValueError",
        "assert": "assert x",
    }
    if kind in simple:
        return [pad + simple[kind]]
    if kind == "boolop":
        operator = " or " if stmt[2] else " and "
        return [f"{pad}v = " + operator.join(["x"] * stmt[1])]
    if kind == "comprehension":
        clauses = " ".join(f"for i{n} in x" for n in range(stmt[1]))
        return [f"{pad}v = [1 {clauses}{' if x' if stmt[2] else ''}]"]
    if kind == "if":
        out = []
        for i, arm in enumerate(stmt[1]):
            out += part("if x:" if i == 0 else "elif x:", arm)
        return out + (part("else:", stmt[2]) if stmt[2] else [])
    if kind in ("for", "while"):
        header = "for i in x:" if kind == "for" else "while x:"
        return part(header, stmt[1]) + (part("else:", stmt[2]) if stmt[2] else [])
    if kind == "try":
        out = part("try:", stmt[1])
        for handler in stmt[2]:
            out += part("except ValueError:", handler)
        out += part("else:", stmt[3]) if stmt[3] else []
        return out + (part("finally:", stmt[4]) if stmt[4] else [])
    if kind == "match":
        out = [f"{pad}match x:"]
        for i, case in enumerate(stmt[1]):
            out += [f"{deeper}case {i}:", *render(case, deeper + "    ")]
        return out
    header = {"with": "with x:", "def": "def inner():", "class": "class Inner:"}[kind]
    return part(header, stmt[1])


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
    for shape in (*LEAVES, *COMPOUND, "bumps 0", "bumps 1", "bumps 2", "bumps 3", "split"):
        assert seen[shape] > 0, (shape, seen)


def test_overall_complexity_needs_seven_functions_and_a_mean_above_four() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=200)
    def run(tc: hegel.TestCase) -> None:
        counts = tc.draw(gs.lists(gs.sampled_from([3, 4, 4, 4, 5, 8]), min_size=5, max_size=9))
        methods = tc.draw(gs.integers(0, len(counts)))  # the first ones go in a class
        lines: list[str] = []
        for i, count in enumerate(counts):
            pad = "    " if i < methods else ""
            if i == 0 and methods:
                lines.append("class C:")
            lines.append(f"{pad}def f{i}(x):")
            # A nested function is part of its parent's count, not an eighth function.
            lines.append(f"{pad}    def inner():")
            lines.append(f"{pad}        pass")
            for _ in range(count - 1):
                lines += [f"{pad}    if x:", f"{pad}        pass"]
        source = "\n".join(lines) + "\n"
        tc.note(source)

        measured = len(counts) >= 7
        mean = Fraction(sum(counts), len(counts))
        assert mean_complexity(ast.parse(source)) == (
            pytest.approx(float(mean)) if measured else None
        )
        found = [f.value for f in file_findings(source).kept if f.smell == SMELL_OVERALL]
        # The value is rounded up to two decimals.
        assert found == ([math.ceil(mean * 100) / 100] if measured and mean > 4 else [])

        seen["too few, high mean"] += not measured and mean > 4
        seen["exactly seven"] += len(counts) == 7 and mean > 4
        seen["mean exactly four"] += measured and mean == 4
        seen["mean above"] += measured and mean > 4
        seen["mean below"] += measured and mean < 4
        seen["rounded up"] += measured and mean > 4 and (mean * 100).denominator > 1

    run()
    for shape in (
        "too few, high mean",
        "exactly seven",
        "mean exactly four",
        "mean above",
        "mean below",
        "rounded up",
    ):
        assert seen[shape] > 0, (shape, seen)
