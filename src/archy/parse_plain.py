"""Whether a module is plain enough that what it binds can be read off it (#1936).

Loops, `with`, `except` handlers, `:=` and `globals()[...] =` bind names that
`ParseResult.bindings` does not record, so a star re-export is followed only
between modules made of imports, definitions and simple assignments.

archy:owns        has_literal_all, is_plain
"""

from __future__ import annotations

from tree_sitter import Node

from archy.parse_strings import _node_text

_PLAIN = frozenset(
    {
        "comment",
        "import_statement",
        "import_from_statement",
        "future_import_statement",
        "function_definition",
        "class_definition",
        "decorated_definition",
        "pass_statement",
    }
)
_ASSIGNMENTS = ("assignment", "augmented_assignment")
_ALL_CALLS = ("__all__.extend", "__all__.append")


def is_plain(root: Node, source: bytes) -> bool:
    """Every top-level statement of `root` is one whose bindings are recorded."""
    return all(
        node.type in _PLAIN or _is_plain_expression(node, source) for node in root.named_children
    )


def has_literal_all(root: Node, source: bytes) -> bool:
    """Every top-level write of `__all__` spells its names out, so none is missed."""
    written = (_written_to_all(node, source) for node in _top_expressions(root))
    return all(_is_literal(value) for value in written if value is not None)


def _top_expressions(root: Node) -> list[Node]:
    return [
        node.named_children[0]
        for node in root.named_children
        if node.type == "expression_statement"
    ]


def _is_plain_expression(node: Node, source: bytes) -> bool:
    if node.type != "expression_statement" or node.named_child_count != 1:
        return False
    child = node.named_children[0]
    if child.type == "string":
        return True
    if child.type in _ASSIGNMENTS:
        return _binds_names_only(child.child_by_field_name("left")) and not _has_walrus(child)
    return _written_to_all(child, source) is not None


def _binds_names_only(target: Node | None) -> bool:
    """Not `a.x = ...` or `globals()["x"] = ...`, which write somewhere unread."""
    if target is None:
        return False
    if target.type == "identifier":
        return True
    parts = target.named_children
    return target.type in ("pattern_list", "tuple_pattern") and all(map(_binds_names_only, parts))


def _has_walrus(node: Node) -> bool:
    pending = [node]
    while pending:
        current = pending.pop()
        if current.type == "named_expression":
            return True
        pending += current.named_children
    return False


def _written_to_all(node: Node, source: bytes) -> Node | None:
    """The value `node` puts into `__all__`, when it writes it at all."""
    if node.type in _ASSIGNMENTS:
        target, value = node.child_by_field_name("left"), node.child_by_field_name("right")
    elif node.type == "call":
        target, value = node.child_by_field_name("function"), node.child_by_field_name("arguments")
    else:
        return None
    wanted = ("__all__",) if node.type in _ASSIGNMENTS else _ALL_CALLS
    return value if target is not None and _node_text(target, source) in wanted else None


def _is_literal(value: Node) -> bool:
    """A string, or a list, tuple or argument list of nothing but literals."""
    if value.type == "string":
        return all(part.type != "interpolation" for part in value.named_children)
    containers = ("list", "tuple", "argument_list")
    return value.type in containers and all(
        _is_literal(part) for part in value.named_children if part.type != "comment"
    )
