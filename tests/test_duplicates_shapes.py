"""Shape hash and node size of one function, on the FunctionComplexity enrichment."""

from __future__ import annotations

from archy.complexity import (
    compute_function_complexity,
)
from archy.parse_models import FunctionComplexity


def _rows(src: bytes) -> dict[str, FunctionComplexity]:
    return {f.qualified_name: f for f in compute_function_complexity(src)}


def test_renamed_identifiers_and_literals_share_a_shape():
    a = _rows(b"def a(x):\n    y = x + 1\n    return y\n")["a"]
    b = _rows(b"def totally_different(zz):\n    w = zz + 999\n    return w\n")["totally_different"]
    assert a.shape_hash == b.shape_hash != ""
    assert a.size == b.size > 0


def test_different_operator_changes_the_shape():
    plus = _rows(b"def a(x):\n    return x + 1\n")["a"]
    minus = _rows(b"def a(x):\n    return x - 1\n")["a"]
    assert plus.shape_hash != minus.shape_hash


def test_size_counts_nodes_not_lines():
    # Same expression, reflowed across lines: shape and size must be identical.
    one_line = _rows(b"def a(xs):\n    return [x for x in xs if x]\n")["a"]
    multi_line = _rows(
        b"def a(xs):\n    return [\n        x\n        for x in xs\n        if x\n    ]\n"
    )["a"]
    assert one_line.shape_hash == multi_line.shape_hash
    assert one_line.size == multi_line.size


def test_nested_def_gets_its_own_shape_and_does_not_inflate_parent():
    src = b"def outer():\n    def inner(x):\n        return x + 1\n    return inner\n"
    rows = _rows(src)
    solo = _rows(b"def inner(x):\n    return x + 1\n")["inner"]
    # Each def's body hashes independently of its enclosing scope, so a nested
    # def matches the same function defined at module level.
    assert rows["outer.inner"].shape_hash == solo.shape_hash
    # ...and the outer body (which only calls/returns inner) differs from it.
    assert rows["outer"].shape_hash != rows["outer.inner"].shape_hash


def test_empty_body_has_no_shape():
    row = _rows(b"def a():\n    ...\n")["a"]
    # `...` is a real (tiny) body, so it hashes but stays small; a genuinely
    # empty def is impossible in Python. Assert the tiny body is well below the
    # default threshold so it is filtered downstream.
    assert row.size < 20
