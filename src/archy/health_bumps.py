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
    for child in ast.iter_child_nodes(node):
        yield from _from_child(node, child)


def _from_child(parent: ast.AST, child: ast.AST) -> Iterator[ast.AST]:
    if isinstance(child, (ast.If, *_LOOPS)):
        yield child
        return
    ternary = isinstance(child, ast.IfExp) and isinstance(parent, ast.Assign | ast.Expr)
    if ternary or isinstance(child, ast.ExceptHandler):
        yield child
    yield from _constructs(child)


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
    rest = node.orelse
    while len(rest) == 1 and isinstance(rest[0], ast.If) and is_elif(node, rest[0]):
        node = rest[0]
        arms.append(node.body)
        rest = node.orelse
    if rest:
        arms.append(rest)
    return arms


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
        if split:
            total += split
        elif branch or (index == 0 and level >= 1):
            total += 1
    return total
