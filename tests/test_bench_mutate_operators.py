"""The operator catalogue of `bench/mutate.py` (#894), every expected mutant hand-written."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import _mutants  # ty: ignore[unresolved-import]  (added to sys.path above)

M = Path("m.py")


def _mutated(source: str) -> list[tuple[str, str]]:
    """(label, the whole mutated source) for every mutant of `source`."""
    return [(m.label, _mutants.apply(source, m)) for m in _mutants.mutants(M, source)]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("a == b", [("equality flipped", "a != b")]),
        ("a != b", [("inequality flipped", "a == b")]),
        ("a >= b", [("boundary loosened", "a > b")]),
        ("a <= b", [("boundary loosened", "a < b")]),
        ("a > b", [("boundary widened", "a >= b")]),
        ("a < b", [("boundary widened", "a <= b")]),
        ("a in b", [("membership flipped", "a not in b")]),
        ("a not  in b", [("membership flipped", "a in b")]),
        ("(a) <(b)< c", [("boundary widened", "(a) <=(b)< c"),
                         ("boundary widened", "(a) <(b)<= c")]),
        ("a and b and c", [("and -> or", "a or b and c"), ("and -> or", "a and b or c")]),
        ("a or b", [("or -> and", "a and b")]),
        ("not a", [("not removed", "a")]),
        ("x and not(a)", [("and -> or", "x or not(a)"), ("not removed", "x and (a)")]),
        ("f(True, False)", [("constant changed", "f(False, False)"),
                            ("constant changed", "f(True, True)")]),
        ("f(0, 2.5)", [("constant changed", "f(1, 2.5)"), ("constant changed", "f(0, 3.5)")]),
        # The tree counts columns in bytes; each accented letter is two.
        ("f('éé', a == b)", [("equality flipped", "f('éé', a != b)")]),
        # Nothing to mutate: prose, identity tests, and a number `+ 1` cannot change.
        ("'a == 1 and not b'  # c >= 2", []),
        ("a is not b", []),
        ("f(None, 'x', 1e300)", []),
        ("-x", []),
    ],
)  # fmt: skip
def test_each_operator(line: str, expected: list[tuple[str, str]]):
    assert _mutated(f"{line}\n") == [(label, f"{changed}\n") for label, changed in expected]


def test_a_returned_value_becomes_none():
    source = "def f(a):\n    return (a +\n            a)\n"

    assert _mutated(source) == [("return value -> None", "def f(a):\n    return (None)\n")]
    (mutant,) = _mutants.mutants(M, source)
    assert (mutant.line, mutant.last) == (1, 2)


@pytest.mark.parametrize(
    ("value", "labels"),
    [("True", ["constant changed"]), ("False", ["constant changed"]), ("None", []), ("", [])],
)
def test_a_bool_or_empty_return_is_left_to_the_constant_flip(value: str, labels: list[str]):
    assert [label for label, _ in _mutated(f"def f():\n    return {value}\n")] == labels


def test_annotations_are_not_mutated():
    source = "def f(a: x[1] = 2) -> y[3]:\n    b: z[4] = 5\n"

    assert [changed for _, changed in _mutated(source)] == [
        source.replace("= 2", "= 3"),
        source.replace("= 5", "= 6"),
    ]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"old": "!="}, "no longer where it was found"),
        ({"new": "=="}, "the same program"),
        ({"new": "="}, "does not parse"),
    ],
)
def test_a_mutant_that_does_not_apply_raises(change: dict[str, str], reason: str):
    source = "f(a == b)\n"
    (mutant,) = _mutants.mutants(M, source)
    mutant = replace(mutant, new="= =") if change == {"new": "="} else replace(mutant, **change)

    with pytest.raises(_mutants.NotApplied, match=reason):
        _mutants.apply(source, mutant)
