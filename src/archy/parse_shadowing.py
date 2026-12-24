"""Whether a call's head is a function's own name rather than the imported one.

A parameter or local called `app` hides an imported `app`, so `app.config.update()`
there calls into no module (#1578). The scopes read are functions, lambdas and
comprehensions. Module and class bodies are not: there the answer depends on the
order the statements run in.

archy:owns        Shadowing
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from tree_sitter import Node

from archy.parse_models import CallRef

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
    "as_pattern": "alias",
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
    "typed_parameter",
)


class Shadowing:
    """Answers for the calls of one file, reading each function body once."""

    def __init__(self, imported: frozenset[str]) -> None:
        self._imported = imported
        self._bindings: dict[int, _Bindings] = {}

    def visible(self, calls: Iterable[tuple[Node, CallRef | None]]) -> Iterator[CallRef]:
        """The calls that can still reach the module their head was imported as."""
        for node, ref in calls:
            if ref is None:
                continue
            if not self.hides(node, ref.head):
                yield ref

    def hides(self, call: Node, head: str) -> bool:
        # Only an imported name can become an edge, so no other needs the walk.
        if head not in self._imported:
            return False
        child, scope = call, call.parent
        while scope is not None:
            verdict = self._verdict(scope, child, head)
            if verdict is not None:
                return verdict
            child, scope = scope, scope.parent
        return False

    def _verdict(self, scope: Node, child: Node, head: str) -> bool | None:
        """True: hidden. False: the name is the import. None: ask the scope outside."""
        if scope.type in _COMPREHENSIONS:
            return True if head in _comprehension_names(scope, child) else None
        # Defaults, annotations and decorators are evaluated outside the function.
        if scope.type not in _FUNCTIONS or child != scope.child_by_field_name("body"):
            return None
        if scope.id not in self._bindings:
            self._bindings[scope.id] = _Bindings(scope)
        return self._bindings[scope.id].verdict(head)


class _Bindings:
    def __init__(self, function: Node) -> None:
        self.imported: set[str] = set()
        self.declared_global: set[str] = set()
        self.declared_nonlocal: set[str] = set()
        self.local: set[str] = set(_parameter_names(function))
        for node in _own_nodes(function.child_by_field_name("body")):
            self._read(node)

    def _read(self, node: Node) -> None:
        if node.type in ("function_definition", "class_definition"):
            self.local.update(_names_in(node.child_by_field_name("name")))
        elif node.type in ("import_statement", "import_from_statement"):
            self.imported.update(_imported_names(node))
        elif node.type == "global_statement":
            self.declared_global.update(_text(child) for child in node.named_children)
        elif node.type == "nonlocal_statement":
            self.declared_nonlocal.update(_text(child) for child in node.named_children)
        elif node.type in _TARGET_FIELDS:
            self.local.update(_names_in(node.child_by_field_name(_TARGET_FIELDS[node.type])))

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
        if node.type not in _OWN_SCOPE:
            pending += node.named_children


def _parameter_names(function: Node) -> Iterator[str]:
    parameters = function.child_by_field_name("parameters")
    for parameter in [] if parameters is None else parameters.named_children:
        name = parameter.child_by_field_name("name")
        yield from _names_in(parameter if name is None else name)


def _comprehension_names(comprehension: Node, child: Node) -> set[str]:
    """The loop targets `child` can see: its first iterable runs outside the comprehension."""
    clauses = [c for c in comprehension.named_children if c.type == "for_in_clause"]
    if clauses and child == clauses[0]:
        return set()
    return {name for c in clauses for name in _names_in(c.child_by_field_name("left"))}


def _names_in(target: Node | None) -> Iterator[str]:
    """The plain names a target binds; `a.b = x` and `a[0] = x` bind none."""
    if target is None:
        return
    if target.type == "identifier":
        yield _text(target)
    elif target.type in _WRAPPERS:
        for child in target.named_children:
            yield from _names_in(child)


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
