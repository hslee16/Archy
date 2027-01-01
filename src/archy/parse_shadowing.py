"""Whether a call's head is a function's own name rather than the imported one.

A parameter or local called `app` hides an imported `app`, so `app.config.update()`
there calls into no module (#1578). The scopes read are functions, lambdas and
comprehensions. Module bodies are not, and a class body only keeps a call: there
the answer depends on the order the statements run in. PEP 695 type parameters and
`if TYPE_CHECKING:` inside a function are not read.

archy:owns        Shadowing
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Iterator
from typing import TypeAlias

from tree_sitter import Node

from archy.parse_models import CallRef

# A linked list, so that the calls under one scope share its tail.
_Scopes: TypeAlias = "tuple[Node, _Scopes] | None"

_FUNCTIONS = ("function_definition", "lambda")
_OWN_SCOPE = ("function_definition", "class_definition", "lambda")
_COMPREHENSIONS = (
    "list_comprehension",
    "set_comprehension",
    "dictionary_comprehension",
    "generator_expression",
)
# The field holding the target of each statement that binds one.
_TARGET_FIELDS = {
    "assignment": "left",
    "augmented_assignment": "left",
    "for_statement": "left",
    "named_expression": "name",
    # `with` and `except`; a `case ... as` has no such field and is a capture below.
    "as_pattern": "alias",
}
# The child of each `case` pattern node that is a capture.
_CAPTURES = {
    "case_pattern": "dotted_name",
    "keyword_pattern": "dotted_name",
    "splat_pattern": "identifier",
    "as_pattern": "identifier",
}
_WRAPPERS = (
    "pattern_list",
    "tuple_pattern",
    "list_pattern",
    "list_splat_pattern",
    "dictionary_splat_pattern",
    "tuple",
    "list",
    "parenthesized_expression",
    "as_pattern_target",
    "expression_list",
    "typed_parameter",
)


# Every node type `_Bindings._read` reads a name from.
_BINDERS = frozenset(
    {
        "function_definition",
        "class_definition",
        "import_statement",
        "import_from_statement",
        "global_statement",
        "nonlocal_statement",
        "delete_statement",
        *_TARGET_FIELDS,
        *_CAPTURES,
    }
)


class Shadowing:
    """Answers for the calls of one file, walking down to them once.

    Asking each call for its parents instead is cubic in the depth of an expression,
    since tree-sitter finds a parent from the root.
    """

    def __init__(self, imported: frozenset[str]) -> None:
        self._imported = imported
        self._bindings: dict[int, _Bindings] = {}

    def visible(
        self, root: Node, calls: Iterable[tuple[Node, CallRef | None]]
    ) -> Iterator[CallRef]:
        """The calls that can still reach the module their head was imported as."""
        found = [(node, ref) for node, ref in calls if ref is not None]
        # Only an imported name can become an edge, so no other needs the walk.
        hidden = self._hidden(
            root, {node.id: (node, ref.head) for node, ref in found if ref.head in self._imported}
        )
        yield from (ref for node, ref in found if node.id not in hidden)

    def _hidden(self, root: Node, asked: dict[int, tuple[Node, str]]) -> set[int]:
        hidden = {
            node.id
            for node, scopes in _scopes_around(root, [node for node, _ in asked.values()])
            if self._shadowed(scopes, asked[node.id][1])
        }
        if not hidden:
            return hidden
        outward = self._nonlocal_imports(root)
        return {key for key in hidden if asked[key][1] not in outward}

    def _shadowed(self, scopes: _Scopes, head: str) -> bool:
        innermost = True
        while scopes is not None:
            scope, scopes = scopes
            verdict = self._verdict(scope, head, innermost)
            if verdict is not None:
                return verdict
            innermost = False
        return False

    def _verdict(self, scope: Node, head: str, innermost: bool) -> bool | None:
        """True: hidden. False: the name is the import. None: ask the scope outside."""
        if scope.type in _COMPREHENSIONS:
            return True if head in _comprehension_names(scope) else None
        if scope.type in _FUNCTIONS:
            return self._bindings_of(scope).verdict(head)
        # A class body's names are seen by its own statements, not by the scopes inside it.
        return False if innermost and self._bindings_of(scope).binds(head) else None

    def _nonlocal_imports(self, root: Node) -> set[str]:
        """Names some scope imports into an enclosing one (`nonlocal x`, `import x`).

        Read for the whole file, so such a name keeps every call: which function
        receives it depends on the nesting, and a kept edge is the safer answer.
        """
        names: set[str] = set()
        for scope in _named_scopes(root):
            bound = self._bindings_of(scope)
            names |= bound.imported & bound.declared_nonlocal
        return names

    def _bindings_of(self, scope: Node) -> _Bindings:
        if scope.id not in self._bindings:
            self._bindings[scope.id] = _Bindings(scope)
        return self._bindings[scope.id]


def _named_scopes(root: Node) -> Iterator[Node]:
    """Every function and class under `root`."""
    pending = [root]
    while pending:
        node = pending.pop()
        pending += node.named_children
        if node.type in ("function_definition", "class_definition"):
            yield node


def _scopes_around(root: Node, targets: list[Node]) -> Iterator[tuple[Node, _Scopes]]:
    """Each target with the scopes it runs in, innermost first."""
    wanted = {node.id for node in targets}
    starts = sorted(node.start_byte for node in targets)
    pending: list[tuple[Node, _Scopes]] = [(root, None)] if targets else []
    while pending:
        node, scopes = pending.pop()
        if node.id in wanted:
            yield node, scopes
        pending += [
            (child, (node, scopes) if _enters(node, child) else scopes)
            for child in node.named_children
            if _holds(child, starts)  # only the branches with a target are walked
        ]


def _holds(node: Node, starts: list[int]) -> bool:
    index = bisect_left(starts, node.start_byte)
    return index < len(starts) and starts[index] < node.end_byte


def _enters(node: Node, child: Node) -> bool:
    """Whether `child` runs in a scope of its own that `node` opens.

    A function's or class's defaults, annotations, decorators and bases run outside
    it, as does a comprehension's first iterable.
    """
    if node.type in _COMPREHENSIONS:
        clauses = (c for c in node.named_children if c.type == "for_in_clause")
        return child != next(clauses, None)
    return node.type in _OWN_SCOPE and child == node.child_by_field_name("body")


class _Bindings:
    """What one function or class body binds."""

    def __init__(self, function: Node) -> None:
        self.imported: set[str] = set()
        self.declared_global: set[str] = set()
        self.declared_nonlocal: set[str] = set()
        self.local: set[str] = set(_parameter_names(function))
        for node in _own_nodes(function.child_by_field_name("body")):
            if node.type in _BINDERS:  # most nodes bind nothing
                self._read(node)

    def _read(self, node: Node) -> None:
        if node.type in ("function_definition", "class_definition"):
            self.local.update(_names_in(node.child_by_field_name("name")))
        elif node.type in ("import_statement", "import_from_statement"):
            self.imported.update(_imported_names(node))
        elif node.type in ("global_statement", "nonlocal_statement"):
            self._read_declaration(node)
        else:
            self.local.update(_bound_by(node))

    def _read_declaration(self, node: Node) -> None:
        declared = (
            self.declared_global if node.type == "global_statement" else self.declared_nonlocal
        )
        declared.update(_text(child) for child in node.named_children)

    def binds(self, head: str) -> bool:
        return head in self.imported or head in self.declared_global or head in self.local

    def verdict(self, head: str) -> bool | None:
        if head in self.declared_global or head in self.imported:
            return False
        if head in self.declared_nonlocal:
            return None
        return True if head in self.local else None


def _own_nodes(body: Node | None) -> Iterator[Node]:
    """Every node of a function body, without entering a nested scope."""
    pending = [] if body is None else [body]
    while pending:
        node = pending.pop()
        yield node
        # A nested scope's defaults and base classes are evaluated out here.
        body_only = node.child_by_field_name("body") if node.type in _OWN_SCOPE else None
        pending += [child for child in node.named_children if child != body_only]


def _bound_by(node: Node) -> Iterator[str]:
    """The names a statement or expression binds, imports and definitions apart."""
    field = _TARGET_FIELDS.get(node.type)
    target = None if field is None else node.child_by_field_name(field)
    if target is not None:
        yield from _names_in(target)
    elif node.type == "delete_statement":
        for child in node.named_children:
            yield from _names_in(child)
    elif node.type in _CAPTURES:
        # A `case` pattern. A dotted `a.b` is yielded whole and matches no head.
        wanted = _CAPTURES[node.type]
        yield from (_text(child) for child in node.named_children if child.type == wanted)


def _parameter_names(function: Node) -> Iterator[str]:
    parameters = function.child_by_field_name("parameters")
    for parameter in [] if parameters is None else parameters.named_children:
        name = parameter.child_by_field_name("name")
        yield from _names_in(parameter if name is None else name)


def _comprehension_names(comprehension: Node) -> set[str]:
    clauses = (c for c in comprehension.named_children if c.type == "for_in_clause")
    return {name for c in clauses for name in _names_in(c.child_by_field_name("left"))}


def _names_in(target: Node | None) -> Iterator[str]:
    """The plain names a target binds; `a.b = x` and `a[0] = x` bind none."""
    pending = [] if target is None else [target]
    while pending:
        node = pending.pop()
        if node.type == "identifier":
            yield _text(node)
        elif node.type in _WRAPPERS:
            pending += node.named_children


def _imported_names(statement: Node) -> Iterator[str]:
    for name in statement.children_by_field_name("name"):
        if name.type == "aliased_import":
            yield from _names_in(name.child_by_field_name("alias"))
        elif statement.type == "import_statement":
            yield _text(name).partition(".")[0]
        else:
            yield _text(name)


def _text(node: Node) -> str:
    return "" if node.text is None else node.text.decode("utf-8", "replace")
