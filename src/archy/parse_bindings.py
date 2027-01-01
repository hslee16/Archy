"""What a module body binds, and what its `__all__` spells out.

archy:owns        extract_module_name, module_bindings, star_names
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterator

from tree_sitter import Node

from archy.complexity import _node_text
from archy.parse_guards import Guards
from archy.parse_models import STAR_BINDING
from archy.parse_strings import str_value

# What a module body holds that runs in the module's own namespace.
_NOT_THIS_NAMESPACE = ("function_definition", "class_definition", "lambda", "except_clause")


_CONDITIONAL = (
    "if_statement",
    "try_statement",
    "for_statement",
    "while_statement",
    "with_statement",
    "match_statement",
)


def module_bindings(
    root: Node, source: bytes, guards: Guards, *, certain: bool = False
) -> Iterator[tuple[str, int]]:
    """`ParseResult.bindings`: what the module body binds, `except` handlers apart.

    With `certain`, only what always runs and takes the name: nothing in a
    conditional statement, and no `x = wrap(x)`, which derives from what `x` was.
    """
    skip = _CONDITIONAL if certain else ()
    pending = [root]
    while pending:
        node = pending.pop()
        for name in _bound_here(node, source):
            if not (certain and _is_derived(node, name, source)):
                yield name, node.start_point[0] + 1
        if node.type not in _NOT_THIS_NAMESPACE + skip:
            pending += reversed([child for child in node.named_children if not guards.cover(child)])


def _is_derived(node: Node, name: str, source: bytes) -> bool:
    """Whether the assignment `node` reads `name` to make its new value."""
    if node.type != "assignment":
        return False
    pending = [node.child_by_field_name("right")]
    while pending:
        current = pending.pop()
        if current is None:
            continue
        if current.type == "identifier" and _node_text(current, source) == name:
            return True
        pending += _read_children(current)
    return False


def _read_children(node: Node) -> list[Node]:
    """The children of `node` that can read a variable: not `a.x`'s or `f(x=1)`'s `x`."""
    label = {"attribute": "attribute", "keyword_argument": "name"}.get(node.type)
    skipped = None if label is None else node.child_by_field_name(label)
    return [child for child in node.named_children if child != skipped]


def star_names(root: Node, source: bytes) -> tuple[str, ...] | None:
    """`ParseResult.star_names`: the strings written into `__all__` at module level.

    Read from `__all__ = [...]`, `__all__ += [...]` and `__all__.extend([...])`,
    at the top level or inside an `if` or `try`.
    """
    writes: list[Node] = []
    pending = [root]
    while pending:
        node = pending.pop()
        if _writes_all(node, source):
            writes.append(node)
        elif node.type not in _NOT_THIS_NAMESPACE:
            pending += reversed(node.named_children)
    if not writes:
        return None
    return tuple(name for node in writes for name in _strings_under(node, source))


def _writes_all(node: Node, source: bytes) -> bool:
    if node.type in ("assignment", "augmented_assignment"):
        target = node.child_by_field_name("left")
    elif node.type == "call":
        function = node.child_by_field_name("function")
        is_attribute = function is not None and function.type == "attribute"
        target = function.child_by_field_name("object") if is_attribute else None
    else:
        return False
    return target is not None and _node_text(target, source) == "__all__"


def _strings_under(node: Node, source: bytes) -> Iterator[str]:
    pending = [node]
    while pending:
        current = pending.pop()
        if current.type == "string":
            value = str_value(current, source)
            if value is not None:
                yield value
        else:
            pending += reversed(current.named_children)


def _bound_here(node: Node, source: bytes) -> list[str]:
    """The names `node` itself binds, for the statement kinds `ImportRef` does not cover."""
    read = _READERS.get(node.type)
    return read(node, source) if read else []


def _defined_name(node: Node, source: bytes) -> list[str]:
    name = node.child_by_field_name("name")
    return [] if name is None else [_node_text(name, source)]


def _assigned_names(node: Node, source: bytes) -> list[str]:
    if node.child_by_field_name("right") is None:
        return []
    return _target_names(node.child_by_field_name("left"), source)


def _imported_packages(node: Node, source: bytes) -> list[str]:
    return [
        extract_module_name(child, source).partition(".")[0]
        for child in node.children_by_field_name("name")
        if child.type != "aliased_import"
    ]


def _star_binding(node: Node, source: bytes) -> list[str]:
    return [STAR_BINDING for child in node.named_children if child.type == "wildcard_import"]


_READERS: dict[str, Callable[[Node, bytes], list[str]]] = {
    "function_definition": _defined_name,
    "class_definition": _defined_name,
    "assignment": _assigned_names,
    "import_statement": _imported_packages,
    "import_from_statement": _star_binding,
}


def _target_names(node: Node | None, source: bytes) -> list[str]:
    """The plain names an assignment target binds; `a.b = x` and `a[0] = x` bind none."""
    if node is None:
        return []
    if node.type == "identifier":
        return [_node_text(node, source)]
    if node.type in ("pattern_list", "tuple_pattern", "list_pattern", "list_splat_pattern"):
        return [name for child in node.named_children for name in _target_names(child, source)]
    return []


def extract_module_name(node: Node, source: bytes) -> str:
    """The module name an import means, built from tokens so spacing and continuations
    are ignored. Python reads an identifier in NFKC, so however the source composes
    `pké`, it names one module (#1840).
    """
    name = _spelled_module_name(node, source)
    return name if name.isascii() else unicodedata.normalize("NFKC", name)


def _spelled_module_name(node: Node, source: bytes) -> str:
    if node.type == "aliased_import":
        inner = node.child_by_field_name("name")
        return _spelled_module_name(inner, source) if inner is not None else ""
    if node.type == "dotted_name":
        return ".".join(
            _node_text(child, source) for child in node.named_children if child.type == "identifier"
        )
    if node.type == "relative_import":
        return "".join(
            _spelled_module_name(child, source)
            for child in node.named_children
            if child.type in ("import_prefix", "dotted_name")
        )
    if node.type == "import_prefix":
        return "." * sum(child.type == "." for child in node.children)
    return _node_text(node, source)
