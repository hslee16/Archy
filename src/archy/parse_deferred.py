"""Whether an import waits for something other than its module being imported,
and the `if __name__ == "__main__":` test that both that and entrypoints use.

archy:owns        has_main_guard, is_deferred, runs_only_as_script, tests_for_main
"""

from __future__ import annotations

from archy.parse_guards import _DEEPEST, _nests_past
from archy.parse_strings import _node_text, str_value


def is_deferred(node, source: bytes) -> bool:
    """True if the import at `node` does not run when its module is imported.

    That is one inside a function or lambda body, a PEP 810 `lazy import`, or one
    in the body of the `__main__` guard (#1941).

    A class body runs at import time, so it does not defer. Unsure answers False,
    so a doubtful import still counts as an import-time edge (#1191).
    """
    parent = node.parent
    while parent is not None:
        if parent.type in ("function_definition", "lambda"):
            return True
        parent = parent.parent
    return _follows_lazy_marker(node) or runs_only_as_script(node, source)


def _follows_lazy_marker(node) -> bool:
    """The grammar leaves `lazy` as an ERROR node just before the import it modifies."""
    if _is_first_in_block(node):
        node = node.parent  # `if x:` then `lazy import y`: the marker precedes the block
    marker = node.prev_named_sibling
    if marker is None:
        return False
    return marker.type == "ERROR" and marker.text == b"lazy"


def _is_first_in_block(node) -> bool:
    return (
        node.parent is not None and node.parent.type == "block" and node.prev_named_sibling is None
    )


def runs_only_as_script(node, source: bytes) -> bool:
    """True if `node` is in the body of an `if __name__ == "__main__":`.

    Only the body: an `elif` or `else` runs on import. Run as a script the body
    does execute, but the module is then `__main__`, so nothing imports into a
    half-built copy of it.
    """
    while node.parent is not None:
        parent = node.parent
        if parent.type == "if_statement" and node == parent.child_by_field_name("consequence"):
            cond = parent.child_by_field_name("condition")
            if cond is not None and tests_for_main(cond, source):
                return True
        node = parent
    return False


def has_main_guard(root, source: bytes) -> bool:
    """True if a TOP-LEVEL statement is `if __name__ == "__main__":`.

    Only direct children of the module are checked: a guard nested in a
    function or class never runs as a script entry, so it does not make the
    file an entrypoint.
    """
    for stmt in root.children:
        if stmt.type != "if_statement":
            continue
        cond = stmt.child_by_field_name("condition")
        if cond is not None and tests_for_main(cond, source):
            return True
    return False


def tests_for_main(node, source: bytes) -> bool:
    """True if `node` is `__name__ == "__main__"`, possibly parenthesized or
    one operand of an `and`.

    `(__name__ == "__main__")` and `__name__ == "__main__" and not DEBUG` are
    both written to run only as a script, so both make the file an entrypoint.
    `or` is not followed: its body also runs on import, so it says nothing
    about the file being meant to run directly.
    A test nested past `_DEEPEST` is not treated as a main guard.
    """
    if _nests_past(node, _DEEPEST):
        return False
    if node.type == "parenthesized_expression" and len(node.children) == 3:
        return tests_for_main(node.children[1], source)
    if node.type == "boolean_operator":
        return _and_operand_tests_for_main(node, source)
    if node.type == "comparison_operator":
        return _comparison_tests_for_main(node, source)
    return False


def _and_operand_tests_for_main(node, source: bytes) -> bool:
    """True if `node` is an `and` with an operand that tests for `__main__`."""
    operator = node.child_by_field_name("operator")
    if operator is None or operator.type != "and":
        return False
    sides = (node.child_by_field_name("left"), node.child_by_field_name("right"))
    return any(tests_for_main(side, source) for side in sides if side is not None)


def _comparison_tests_for_main(node, source: bytes) -> bool:
    """True if `node` is `__name__ == "__main__"` in either operand order."""
    if len(node.children) != 3:
        return False
    left, op, right = node.children
    sides = (left, right)
    return (
        op.type == "=="
        and {left.type, right.type} == {"identifier", "string"}
        and any(_is_name_dunder(side, source) for side in sides)
        and any(_is_main_literal(side, source) for side in sides)
    )


def _is_name_dunder(node, source: bytes) -> bool:
    """True for the bare identifier `__name__`."""
    return node.type == "identifier" and _node_text(node, source) == "__name__"


def _is_main_literal(node, source: bytes) -> bool:
    """True for a plain string literal whose VALUE is `__main__`.

    Compared on the parsed content, not the source text, so `"'__main__'"`
    (a different value) does not match. Bytes and f-strings never equal a
    module name at runtime, so only no prefix, `r` or `u` qualifies.
    """
    if node.type != "string":
        return False
    return str_value(node, source) == "__main__"
