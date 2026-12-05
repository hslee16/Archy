"""Which base names a nested class reads from an enclosing class or function (#1027).

The module namespace says nothing about these: a class body sees its own
earlier bindings, and a function body (with every scope inside it) sees all of
its locals. Class bodies further out are not visible. A name declared `global`
and rebound counts as shadowed too: when that runs is not followed.

archy:owns        local_shadows
"""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator

from archy.conventions_namespace import _dotted

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SCOPES = (*_FUNCTIONS, ast.ClassDef)
# `(class name, line)` to the shadowed base names; True where only `class`
# statements bind the name, so it is a class this module defines.
Shadows = dict[tuple[str, int], dict[str, bool]]
_Bound = list[tuple[str, ast.AST]]


def local_shadows(body: list[ast.stmt]) -> Shadows:
    shadows: Shadows = {}
    # A worklist, not recursion: scopes can nest as deep as the source is long.
    pending: list[tuple[ast.AST, dict[str, bool]]] = [
        (node, {}) for node in _own_nodes(body) if isinstance(node, _SCOPES)
    ]
    while pending:
        scope, outer = pending.pop()
        own = list(_own_nodes(ast.iter_child_nodes(scope)))
        bound = [(name, node) for node in own for name in _bound_by(node)]
        for node in own:
            if isinstance(node, ast.ClassDef):
                shadows[node.name, node.lineno] = _seen_by(node, scope, bound, outer)
        # What a function binds is visible further in; what a class body binds is not.
        inherited = outer
        if isinstance(scope, _FUNCTIONS):
            inherited = outer | _merged(bound)
        pending.extend((node, inherited) for node in own if isinstance(node, _SCOPES))
    return shadows


def _seen_by(
    cls: ast.ClassDef, scope: ast.AST, bound: _Bound, outer: dict[str, bool]
) -> dict[str, bool]:
    """The shadowed names among those the bases of `cls` start with."""
    heads = {_dotted(base).partition(".")[0] for base in cls.bases} - {""}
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
        if not isinstance(node, (*_SCOPES, ast.Lambda)):
            pending.extend(ast.iter_child_nodes(node))


def _bound_by(node: ast.AST) -> list[str]:
    if isinstance(node, _SCOPES):
        return [node.name]
    if isinstance(node, ast.alias):
        return [node.asname or node.name.partition(".")[0]]
    if isinstance(node, ast.arg):
        return [node.arg]
    if isinstance(node, ast.Name):
        return [] if isinstance(node.ctx, ast.Load) else [node.id]
    # `except E as x`, `case x`, `case {**x}`.
    name = getattr(node, "name", None) or getattr(node, "rest", None)
    return [name] if isinstance(name, str) else []
