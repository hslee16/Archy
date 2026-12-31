"""Which base names a nested class reads from an enclosing class or function (#1027).

The module namespace says nothing about these: a class body sees its own
earlier bindings, and a function body (with every scope inside it) sees all of
its locals. Class bodies further out are not visible. A name declared `global`
and rebound counts as shadowed too: when that runs is not followed.

archy:owns        local_shadows
"""

from __future__ import annotations

import ast
from bisect import bisect_left
from collections.abc import Iterable, Iterator
from functools import singledispatch

from archy.conventions_namespace import _base_name

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SCOPES = (*_FUNCTIONS, ast.ClassDef)
# `(class name, line)` to the shadowed base names; True where only `class`
# statements bind the name, so it is a class this module defines.
Shadows = dict[tuple[str, int], dict[str, bool]]
_Bound = list[tuple[str, ast.AST]]


def local_shadows(body: list[ast.stmt], nested: Iterable[ast.ClassDef]) -> Shadows:
    """Only the scopes around a class in `nested` are read: walking every
    function of a large package costs far more than the rest of the index."""
    lines = sorted(cls.lineno for cls in nested if cls.bases)
    if not lines:
        return {}
    shadows: Shadows = {}
    # A worklist, not recursion: scopes can nest as deep as the source is long.
    pending: list[tuple[ast.AST, dict[str, bool]]] = [
        (node, {}) for node in _own_nodes(body) if _around(node, lines)
    ]
    while pending:
        scope, outer = pending.pop()
        own = list(_own_nodes(ast.iter_child_nodes(scope)))
        bound = _bindings(scope, own)
        shadows.update(_classes_in(scope, own, bound, outer))
        inherited = _inherited(scope, bound, outer)
        pending.extend((node, inherited) for node in own if _around(node, lines))
    return shadows


def _bindings(scope: ast.AST, own: list[ast.AST]) -> _Bound:
    # `x: int` with no value binds nothing in a class body; in a function it
    # still makes `x` local.
    declared: set[ast.AST] = set()
    if isinstance(scope, ast.ClassDef):
        declared = {n.target for n in own if isinstance(n, ast.AnnAssign) and n.value is None}
    return [(name, node) for node in own if node not in declared for name in _bound_by(node)]


def _classes_in(
    scope: ast.AST, own: list[ast.AST], bound: _Bound, outer: dict[str, bool]
) -> Shadows:
    """What the bases of each class directly in `scope` see shadowed."""
    classes = (node for node in own if isinstance(node, ast.ClassDef))
    return {(c.name, c.lineno): _seen_by(c, scope, bound, outer) for c in classes}


def _around(node: ast.AST, lines: list[int]) -> bool:
    """A scope whose source holds one of `lines`."""
    if not isinstance(node, _SCOPES):
        return False
    at = bisect_left(lines, node.lineno)
    return at < len(lines) and lines[at] <= (node.end_lineno or node.lineno)


def _inherited(scope: ast.AST, bound: _Bound, outer: dict[str, bool]) -> dict[str, bool]:
    """What a function binds is visible further in; what a class body binds is not."""
    return outer | _merged(bound) if isinstance(scope, _FUNCTIONS) else outer


def _seen_by(
    cls: ast.ClassDef, scope: ast.AST, bound: _Bound, outer: dict[str, bool]
) -> dict[str, bool]:
    """The shadowed names among those the bases of `cls` start with."""
    heads = {_base_name(base).partition(".")[0] for base in cls.bases} - {""}
    if not heads:
        return {}
    in_class = isinstance(scope, ast.ClassDef)
    # A class body runs in order; a function's locals are local throughout.
    local = [
        (name, node)
        for name, node in bound
        if node is not cls and not (in_class and getattr(node, "lineno", 0) >= cls.lineno)
    ]
    visible = outer | _merged(local)
    return {head: visible[head] for head in heads if head in visible}


def _merged(bound: _Bound) -> dict[str, bool]:
    only_classes: dict[str, bool] = {}
    for name, node in bound:
        only_classes[name] = only_classes.get(name, True) and isinstance(node, ast.ClassDef)
    return only_classes


def _own_nodes(roots: Iterable[ast.AST]) -> Iterator[ast.AST]:
    """Every node of one scope; a nested scope is yielded, not entered."""
    pending = list(roots)
    while pending:
        node = pending.pop()
        yield node
        if isinstance(node, ast.comprehension):
            # The loop target belongs to the comprehension; a walrus inside does not.
            pending.extend([node.iter, *node.ifs])
        elif not isinstance(node, (*_SCOPES, ast.Lambda)):
            pending.extend(ast.iter_child_nodes(node))


@singledispatch
def _bound_by(node: ast.AST) -> list[str]:
    """The names a node binds in the scope that holds it."""
    # A `def` or `class`, `except E as x`, `case x`, `case {**x}`.
    name = getattr(node, "name", None) or getattr(node, "rest", None)
    return [name] if isinstance(name, str) else []


@_bound_by.register(ast.alias)
def _bound_by_import(node: ast.alias) -> list[str]:
    return [node.asname or node.name.partition(".")[0]]


@_bound_by.register(ast.arg)
def _bound_by_parameter(node: ast.arg) -> list[str]:
    return [node.arg]


@_bound_by.register(ast.Name)
def _bound_by_store(node: ast.Name) -> list[str]:
    return [] if isinstance(node.ctx, ast.Load) else [node.id]
