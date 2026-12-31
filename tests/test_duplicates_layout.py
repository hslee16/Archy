"""Layout and literal kind do not split an exact duplicate cluster (#1916)."""

from __future__ import annotations

import pytest

from archy.complexity import compute_function_complexity

BASE = """def f(a, b):
    x = g(a, b)
    if x > 1:
        return [a, b, x]
    with open(a) as h, open(b) as k:
        x += h(k, "k")
    return x
"""


def _shape(source: str) -> tuple[str, int]:
    [fn] = compute_function_complexity(source.encode())
    return fn.shape_hash, fn.size


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("g(a, b)", "g(\n        a,\n        b,\n    )"),
        ("return [a, b, x]", "return [\n            a,\n            b,\n            x,\n        ]"),
        ("g(a, b)", "g(a, b);"),
        ("if x > 1:", "if (x > 1):"),
        (
            "with open(a) as h, open(b) as k:",
            "with (\n        open(a) as h,\n        open(b) as k,\n    ):",
        ),
        ("x > 1:", "x > 1.0:"),
        ("x > 1:", "x > None:"),
        ("x > 1:", "x > True:"),
        ("def f(a, b):\n", 'def f(a, b):\n    """Words."""\n'),
        ("def f(a, b):\n", 'def f(a, b):\n    # why\n    """Words."""\n'),
    ],
)
def test_the_variant_has_the_same_shape_and_size(old: str, new: str):
    assert old in BASE

    assert _shape(BASE.replace(old, new)) == _shape(BASE)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("(a + b) * c", "a + (b * c)"),
        ("(a, b)", "(a)"),
        ("(a,)", "a"),
        ('g(a, "k")', "g(a, 1)"),
        ("not (a and b)", "not a and b"),
    ],
)
def test_parentheses_that_change_meaning_still_change_the_shape(one: str, other: str):
    def shape(expression: str) -> str:
        return _shape(f"def f(a, b, c):\n    return {expression}\n")[0]

    assert shape(one) != shape(other)


def test_a_string_statement_that_is_not_first_still_counts():
    later = BASE.replace("    return x\n", '    """Words."""\n    return x\n')

    assert _shape(later) != _shape(BASE)
