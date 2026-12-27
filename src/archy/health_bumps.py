"""CodeScene's Bumpy Road count for a function, as probed against `cs review` (#1338).

The rule is the one pre-registered in `docs/research/BUMPY_ROAD_PREREG.md`.

archy:owns        bumpy_road_bumps
"""

from __future__ import annotations

import ast
from collections.abc import Iterator

from archy.health_cc import is_elif

_LOOPS = (ast.For, ast.AsyncFor, ast.While)


def bumpy_road_bumps(fn: ast.AST) -> int:
    """How many separate chunks of nested conditional logic `fn` holds."""
    return sum(_score(node, 0) for node in _constructs(fn))


def _constructs(node: ast.AST) -> Iterator[ast.AST]:
    """The nearest nesting constructs under `node`, looking through everything else.

    A nesting construct is an `if` chain, a loop, an `except` clause or a ternary that
    is assigned or called for effect. An `except` clause does not deepen its body, so
    the constructs in it are yielded beside it.
    """
    # A stack, not recursion: a long expression nests deeper than the call stack (#1571).
    pending = _children(node)
    while pending:
        parent, child = pending.pop()
        if isinstance(child, (ast.If, *_LOOPS)):
            yield child
            continue
        ternary = isinstance(child, ast.IfExp) and isinstance(parent, ast.Assign | ast.Expr)
        if ternary or isinstance(child, ast.ExceptHandler):
            yield child
        pending += _children(child)


def _children(node: ast.AST) -> list[tuple[ast.AST, ast.AST]]:
    """`(node, child)` pairs, last first, so that popping visits them in source order."""
    return [(node, child) for child in reversed(list(ast.iter_child_nodes(node)))]


def _branches(node: ast.AST) -> list[list[ast.AST]]:
    """The nesting constructs of each branch: one per arm of an `if` chain, one for a loop."""
    if isinstance(node, ast.If):
        arms = _arms(node)
    elif isinstance(node, _LOOPS):
        arms = [[*node.body, *node.orelse]]
    else:
        return [[]]
    return [list(_constructs(ast.Module(body=arm, type_ignores=[]))) for arm in arms]


def _arms(node: ast.If) -> list[list[ast.stmt]]:
    """The bodies of an `if`, each `elif` and the `else`, in order."""
    arms = [node.body]
    while (following := _elif_of(node)) is not None:
        node = following
        arms.append(node.body)
    if node.orelse:
        arms.append(node.orelse)
    return arms


def _elif_of(node: ast.If) -> ast.If | None:
    first = node.orelse[0] if len(node.orelse) == 1 else None
    if isinstance(first, ast.If) and is_elif(node, first):
        return first
    return None


def _holds_constructs(node: ast.AST) -> bool:
    return any(_branches(node))


def _score(node: ast.AST, level: int) -> int:
    """The bumps in the construct `node`, which sits inside `level` other constructs.

    A branch that holds constructs which themselves hold constructs is split into their
    bumps. Otherwise it is one bump if it reaches depth 2: a first branch does so by
    holding a construct or by sitting inside another, an `elif` or `else` only by
    holding one.
    """
    total = 0
    for index, branch in enumerate(_branches(node)):
        split = sum(_score(c, level + 1) for c in branch if _holds_constructs(c))
        total += split or _is_one_bump(branch, first=index == 0, level=level)
    return total


def _is_one_bump(branch: list[ast.AST], *, first: bool, level: int) -> bool:
    nested_first_branch = first and level >= 1
    return bool(branch) or nested_first_branch
