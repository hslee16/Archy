"""CodeScene's cyclomatic count for a function, as replicated and measured in #1160.

The rule is the one pre-registered in `docs/research/COMPLEX_METHOD_PREREG.md`
(#1463) and met every threshold in `docs/research/COMPLEX_METHOD_RESULT.md`. It is a
separately named figure: `archy.complexity` and `archy score` do not use it.

archy:owns        cs_cyclomatic, is_elif, mean_complexity
archy:mirrored-by is_elif -> archy.health, archy.health_bumps
"""

from __future__ import annotations

import ast

from archy.health_walk import module_functions

_MIN_FUNCTIONS = 7
_LOOPS_AND_HANDLERS = (
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ExceptHandler,
    ast.Raise,
    ast.comprehension,
)


def cs_cyclomatic(fn: ast.AST) -> int:
    """1, plus each branch `cs` counts anywhere inside `fn`, nested functions included.

    Counted: each `if` (an `elif` is one), each `else:` of an `if`, each `for`, `while`,
    `except` clause and `raise`, each `and`/`or` operand after the first, and each `for`
    clause of a comprehension. Not counted: the `else` of a loop or `try`, a ternary,
    `match`, `assert`, `with`, `finally`, `break`, `continue`, `return`, `not`, a chained
    comparison, or a comprehension's `if` filter.
    """
    total = 1
    stack: list[ast.AST] = [fn]
    while stack:
        node = stack.pop()
        for child in ast.iter_child_nodes(node):
            total += _weight(child)
            stack.append(child)
    return total


def mean_complexity(tree: ast.Module) -> float | None:
    """The mean `cs_cyclomatic` over the functions `cs` measures in the module.

    None with fewer than 7 of them, where `cs` reports no Overall Code Complexity
    whatever the mean (#1339).
    """
    counts = [cs_cyclomatic(fn) for _, fn, _ in module_functions(tree)]
    return sum(counts) / len(counts) if len(counts) >= _MIN_FUNCTIONS else None


def is_elif(parent: ast.If, child: ast.AST) -> bool:
    # An `elif` is an `If` that is the sole `orelse` entry and sits at the same
    # column as its parent `if`; `else:` then a nested `if` sits deeper.
    return (
        isinstance(child, ast.If)
        and parent.orelse == [child]
        and child.col_offset == parent.col_offset
    )


def _weight(node: ast.AST) -> int:
    if isinstance(node, ast.If):
        # `else:` counts, but an `elif` is the nested `If` and is already counted as one.
        has_else = bool(node.orelse) and not is_elif(node, node.orelse[0])
        return 1 + has_else
    if isinstance(node, ast.BoolOp):
        return len(node.values) - 1
    return isinstance(node, _LOOPS_AND_HANDLERS)
