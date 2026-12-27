"""The functions of a module that `archy health` and `archy hotspots` measure (#1243).

archy:owns        module_functions
archy:mirrored-by module_functions -> archy.health, archy.health_cc, archy.hotspots
"""

from __future__ import annotations

import ast

Function = ast.FunctionDef | ast.AsyncFunctionDef
# What can hold a `def` without being one: statements (`if`, `try`, `with`, loops,
# `match`) and the two clause nodes that are not statements. An expression cannot.
_BLOCKS = (ast.stmt, ast.excepthandler, ast.match_case)


def module_functions(tree: ast.Module) -> list[tuple[str, Function, bool]]:
    """(qualified name, node, is a method) for every function `cs review` measures.

    Functions and methods wherever a module or class body puts them: under `if`, `try`,
    `with`, a loop or `match`, and in nested classes. A function inside a function is
    not listed, nor is a method of a class inside one: `cs` measures those as part of
    the outer function (probed for #1243).
    """
    found: list[tuple[str, Function, bool]] = []
    _collect(tree, "", False, found)
    return found


def _collect(
    node: ast.AST, prefix: str, in_class: bool, found: list[tuple[str, Function, bool]]
) -> None:
    pending = [(node, prefix, in_class)]
    while pending:
        current, current_prefix, current_in_class = pending.pop()
        current_found, children = _visit(current, current_prefix, current_in_class)
        found.extend(current_found)
        pending.extend(children)


def _visit(
    node: ast.AST, prefix: str, in_class: bool
) -> tuple[list[tuple[str, Function, bool]], list[tuple[ast.AST, str, bool]]]:
    """Return the function finding and the children to visit for one node."""
    if isinstance(node, Function):
        return [(f"{prefix}{node.name}", node, in_class)], []
    children = []
    for child in reversed(list(ast.iter_child_nodes(node))):
        children.extend(_child_entries(child, prefix, in_class))
    return [], children


def _child_entries(
    child: ast.AST, prefix: str, in_class: bool
) -> list[tuple[ast.AST, str, bool]]:
    """Return zero or one pending entries for a child node."""
    if isinstance(child, Function):
        return [(child, prefix, in_class)]
    if isinstance(child, ast.ClassDef):
        return [(child, f"{prefix}{child.name}.", True)]
    if isinstance(child, _BLOCKS):
        return [(child, prefix, in_class)]
    return []
