from __future__ import annotations

import pytest

from archy.complexity import compute_function_complexity


def _by_name(src: bytes) -> dict[str, int]:
    return {f.qualified_name: f.cyclomatic for f in compute_function_complexity(src)}


def test_no_branches_is_one():
    assert _by_name(b"def f():\n    return 1\n") == {"f": 1}


def test_if_adds_one():
    src = b"def f(x):\n    if x:\n        return 1\n    return 0\n"
    assert _by_name(src) == {"f": 2}


def test_elif_adds_one_more():
    src = (
        b"def f(x):\n"
        b"    if x > 0:\n        return 1\n"
        b"    elif x < 0:\n        return -1\n"
        b"    return 0\n"
    )
    assert _by_name(src) == {"f": 3}


def test_for_and_while_each_add_one():
    src = b"def f(xs):\n    for x in xs:\n        pass\n    while True:\n        break\n"
    assert _by_name(src) == {"f": 3}


def test_except_clauses_add_one_each():
    src = (
        b"def f():\n"
        b"    try:\n        x = 1\n"
        b"    except ValueError:\n        return None\n"
        b"    except KeyError:\n        return None\n"
    )
    assert _by_name(src) == {"f": 3}


def test_boolean_operators_each_add_one():
    # `a and b and c` parses as two boolean_operator nodes (binary,
    # left-associative). Two operators -> +2.
    src = b"def f(a, b, c):\n    return a and b and c\n"
    assert _by_name(src) == {"f": 3}


def test_conditional_expression_adds_one():
    src = b"def f(x):\n    return 1 if x else 0\n"
    assert _by_name(src) == {"f": 2}


def test_comprehension_clauses_count():
    # [x for x in xs if x > 0] -> one for_in_clause + one if_clause -> +2
    src = b"def f(xs):\n    return [x for x in xs if x > 0]\n"
    assert _by_name(src) == {"f": 3}


def test_match_case_counts_refutable_and_guarded_cases_only():
    src = (
        b"def f(x):\n"
        b"    match x:\n"
        b"        case 1:\n            return 'a'\n"
        b"        case 2:\n            return 'b'\n"
        b"        case _:\n            return 'c'\n"
    )
    # Two refutable cases + unguarded wildcard (like else) -> CC = 1 + 2 = 3
    assert _by_name(src)["f"] == 3


def test_match_irrefutable_wildcard_and_capture_match_if_else():
    """Unguarded `case _:` and bare capture `case other:` add 0 like `else:` (#1914)."""
    src = (
        b"def m_wild(x):\n"
        b"    match x:\n"
        b"        case 1:\n            return 'a'\n"
        b"        case _:\n            return 'b'\n"
        b"\n"
        b"def if_else(x):\n"
        b"    if x == 1:\n        return 'a'\n"
        b"    else:\n        return 'b'\n"
        b"\n"
        b"def m_capture(x):\n"
        b"    match x:\n"
        b"        case [a]:\n            return a\n"
        b"        case other:\n            return other\n"
        b"\n"
        b"def m_guarded_wild(x, y):\n"
        b"    match x:\n"
        b"        case 1:\n            return 'a'\n"
        b"        case _ if y:\n            return 'b'\n"
        b"\n"
        b"def m_guarded_capture(x, y):\n"
        b"    match x:\n"
        b"        case other if y:\n            return other\n"
        b"\n"
        b"def m_dotted_value(x):\n"
        b"    match x:\n"
        b"        case mod.VAL:\n            return 1\n"
        b"\n"
        b"def m_sequence_pattern(x):\n"
        b"    match x:\n"
        b"        case a, b:\n            return a\n"
    )
    got = _by_name(src)
    assert got["m_wild"] == got["if_else"] == 2
    assert got["m_capture"] == 2
    assert got["m_guarded_wild"] == 4
    assert got["m_guarded_capture"] == 3
    assert got["m_dotted_value"] == 2
    assert got["m_sequence_pattern"] == 2


def test_methods_qualified_with_class_name():
    src = (
        b"class Foo:\n"
        b"    def bar(self, x):\n"
        b"        if x:\n            return 1\n"
        b"        return 0\n"
    )
    assert _by_name(src) == {"Foo.bar": 2}


def test_nested_function_gets_its_own_row():
    # Outer has no branches; inner has one. Outer must not absorb inner's branch.
    src = (
        b"def outer():\n"
        b"    def inner(x):\n"
        b"        if x:\n            return 1\n"
        b"        return 0\n"
        b"    return inner\n"
    )
    result = _by_name(src)
    assert result == {"outer": 1, "outer.inner": 2}


def test_nested_class_method_qualified_through_outer_function():
    src = (
        b"def outer():\n"
        b"    class Local:\n"
        b"        def m(self, x):\n"
        b"            return x and x\n"
        b"    return Local\n"
    )
    result = _by_name(src)
    assert "outer" in result and result["outer"] == 1
    assert result["outer.Local.m"] == 2


def test_class_body_top_level_branches_do_not_count_for_any_function():
    # `if SOMETHING:` at class scope binds a class attribute conditionally;
    # it's not part of any method. The lone method's CC must stay at 1.
    src = b"class Foo:\n    if True:\n        x = 1\n    def m(self):\n        return self.x\n"
    assert _by_name(src) == {"Foo.m": 1}


def test_assert_does_not_count():
    # archy excludes assert; assert can be compiled out at -O.
    src = b"def f(x):\n    assert x > 0\n    return x\n"
    assert _by_name(src) == {"f": 1}


def test_syntax_error_still_returns_what_it_can():
    # Tree-sitter produces a partial tree; the well-formed function should
    # still appear in the output.
    src = b"def f(x):\n    if x:\n        return 1\n\ndef broken(:\n"
    result = _by_name(src)
    assert result.get("f") == 2


def test_functions_returned_in_line_order():
    src = b"def c():\n    pass\ndef a():\n    pass\ndef b():\n    pass\n"
    names = [f.qualified_name for f in compute_function_complexity(src)]
    assert names == ["c", "a", "b"]


def test_deep_expression_tree_does_not_recursion_error():
    """A ~1000-term concatenation must not crash the whole complexity walk (#650)."""
    terms = b" + ".join(f'"c{i} "'.encode() for i in range(1000))
    src = b"SQL = (" + terms + b")\n\ndef after():\n    return 1\n"
    rows = compute_function_complexity(src)
    by_name = {f.qualified_name: f.cyclomatic for f in rows}
    assert by_name == {"after": 1}
    # Stable order: the function after the deep expression is still present.
    assert [f.qualified_name for f in rows] == ["after"]


def test_fstring_interpolation_branches_count_toward_cyclomatic_while_shape_stays_folded():
    """Count branches inside f-string interpolations without unfolding STR in shape_hash (#1245).

    Hand-worked CC for `infstr` and `same`:
      1 (base)
      + 1 (`x if x else y` conditional_expression)
      + 1 (`for i in x` for_in_clause)
      + 1 (`if i and y` if_clause)
      + 1 (`i and y` boolean_operator)
      = 5
    Plain control: `plain` has `1` (keywords in literal text are not AST branches),
    and shares the same single-`STR` `shape_hash`, `size`, and token bag as `infstr`.
    """
    from archy.complexity import extract_token_bags

    src = (
        b"def infstr(x, y):\n"
        b'    return f"{x if x else y} {[i for i in x if i and y]}"\n'
        b"\n"
        b"def same(x, y):\n"
        b"    return str(x if x else y) + str([i for i in x if i and y])\n"
        b"\n"
        b"def nested(x, y):\n"
        b"    return f\"{f'{x if x else y}'}\"\n"
        b"\n"
        b"def fmt_spec(x, y):\n"
        b"    return f\"{x:{'d' if y else 's'}}\"\n"
        b"\n"
        b"def concat(x):\n"
        b'    return f"{x if x else 0}" "literal"\n'
        b"\n"
        b"def plain(x, y):\n"
        b'    return "if x else y and z"\n'
    )
    rows = {f.qualified_name: f for f in compute_function_complexity(src)}
    assert rows["infstr"].cyclomatic == 5
    assert rows["same"].cyclomatic == 5
    assert rows["nested"].cyclomatic == 2
    assert rows["fmt_spec"].cyclomatic == 2
    assert rows["concat"].cyclomatic == 2
    assert rows["plain"].cyclomatic == 1

    # Shape hash, token count, and Type-3 token bag stay folded as a single STR.
    assert rows["infstr"].shape_hash == rows["plain"].shape_hash != ""
    assert rows["infstr"].size == rows["plain"].size
    bags = extract_token_bags(src)
    assert bags[rows["infstr"].line] == bags[rows["plain"].line]


@pytest.mark.parametrize(
    ("source", "names"),
    [
        (b"class K:\n def p(:\n from x o\n  c", []),
        (b"def i()2:\n    def g():\n    else:", ["i"]),
        (b"def f(:\n  def i():\n  else\n   2", ["f"]),
    ],
)
def test_a_definition_outside_the_body_of_the_one_around_it_is_not_counted(
    source: bytes, names: list[str]
) -> None:
    """Error recovery can hang a `def` off a definition, beside its `body` (#1977)."""
    assert [f.qualified_name for f in compute_function_complexity(source)] == names
