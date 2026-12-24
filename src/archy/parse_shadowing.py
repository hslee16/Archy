"""Whether a call's head is a function's own name rather than the imported one.

A parameter or local called `app` hides an imported `app`, so `app.config.update()`
there calls into no module (#1578). The scopes read are functions, lambdas and
comprehensions. Module bodies are not, and a class body only keeps a call: there
the answer depends on the order the statements run in. PEP 695 type parameters and
`if TYPE_CHECKING:` inside a function are not read.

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


class Shadowing:
    """Answers for the calls of one file, reading each function body once."""

    def __init__(self, imported: frozenset[str]) -> None:
        self._imported = imported
        self._bindings: dict[int, _Bindings] = {}
        self._imported_outward: set[str] | None = None

    def visible(self, calls: Iterable[tuple[Node, CallRef | None]]) -> Iterator[CallRef]:
        """The calls that can still reach the module their head was imported as."""
        for node, ref in calls:
            if ref is None:
                continue
            if not self.hides(node, ref.head):
                yield ref

    def hides(self, call: Node, head: str) -> bool:
        # Only an imported name can become an edge, so no other needs the walk.
        if head not in self._imported or not self._bound_around(call, head):
            return False
        return head not in self._nonlocal_imports(call)

    def _bound_around(self, call: Node, head: str) -> bool:
        child, scope, nested = call, call.parent, False
        while scope is not None:
            # A class body's names are seen by its own statements, not by the
            # functions and comprehensions inside it.
            if not nested and self._class_binds(scope, child, head):
                return False
            verdict = self._verdict(scope, child, head)
            if verdict is not None:
                return verdict
            nested = nested or _opens_scope(scope, child)
            child, scope = scope, scope.parent
        return False

    def _nonlocal_imports(self, node: Node) -> set[str]:
        """Names some scope imports into an enclosing one (`nonlocal x`, `import x`).

        Read for the whole file, so such a name keeps every call: which function
        receives it depends on the nesting, and a kept edge is the safer answer.
        """
        if self._imported_outward is None:
            while node.parent is not None:
                node = node.parent
            self._imported_outward = set()
            for scope in _named_scopes(node):
                bound = self._bindings_of(scope)
                self._imported_outward |= bound.imported & bound.declared_nonlocal
        return self._imported_outward

    def _bindings_of(self, scope: Node) -> _Bindings:
        if scope.id not in self._bindings:
            self._bindings[scope.id] = _Bindings(scope)
        return self._bindings[scope.id]

    def _class_binds(self, scope: Node, child: Node, head: str) -> bool:
        if scope.type != "class_definition" or child != scope.child_by_field_name("body"):
            return False
        body = self._bindings_of(scope)
        return head in body.imported or head in body.declared_global or head in body.local

    def _verdict(self, scope: Node, child: Node, head: str) -> bool | None:
        """True: hidden. False: the name is the import. None: ask the scope outside."""
        if scope.type in _COMPREHENSIONS:
            return True if head in _comprehension_names(scope, child) else None
        # Defaults, annotations and decorators are evaluated outside the function.
        if scope.type not in _FUNCTIONS or child != scope.child_by_field_name("body"):
            return None
        return self._bindings_of(scope).verdict(head)


def _named_scopes(root: Node) -> Iterator[Node]:
    """Every function and class under `root`, without recursing."""
    pending = [root]
    while pending:
        node = pending.pop()
        pending += node.named_children
        if node.type in ("function_definition", "class_definition"):
            yield node


def _opens_scope(scope: Node, child: Node) -> bool:
    """Whether code at `child` is in a scope of its own that skips a class body."""
    if scope.type in _FUNCTIONS:
        return True
    return scope.type in _COMPREHENSIONS and child != _first_clause(scope)


def _first_clause(comprehension: Node) -> Node | None:
    """The clause whose iterable is evaluated outside the comprehension."""
    clauses = (c for c in comprehension.named_children if c.type == "for_in_clause")
    return next(clauses, None)


class _Bindings:
    """What one function or class body binds."""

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
        elif node.type in ("global_statement", "nonlocal_statement"):
            self._read_declaration(node)
        else:
            self.local.update(_bound_by(node))

    def _read_declaration(self, node: Node) -> None:
        declared = (
            self.declared_global if node.type == "global_statement" else self.declared_nonlocal
        )
        declared.update(_text(child) for child in node.named_children)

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


def _comprehension_names(comprehension: Node, child: Node) -> set[str]:
    """The loop targets `child` can see: its first iterable runs outside the comprehension."""
    clauses = [c for c in comprehension.named_children if c.type == "for_in_clause"]
    if child == _first_clause(comprehension):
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
