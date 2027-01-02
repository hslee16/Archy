"""Every test that expects a `ToolError` also says which refusal (#2005).

Both mcp majors turn any exception raised inside a tool into a `ToolError`, so a
bare `pytest.raises(ToolError)` passes on a crash exactly as on the refusal.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path
from typing import TypeGuard

import pytest

_TESTS = Path(__file__).parent


_MATCHES_ANYTHING = (None, "", ".*")


def _names_tool_error(node: ast.AST) -> bool:
    return isinstance(node, ast.Name) and node.id == "ToolError"


def _expects_tool_error(call: ast.expr) -> TypeGuard[ast.Call]:
    if not isinstance(call, ast.Call) or not call.args:
        return False
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr != "raises":
        return False
    return any(map(_names_tool_error, ast.walk(call.args[0])))


def _says_why(call: ast.Call) -> bool:
    """Whether `match=` is there and is not a literal that matches every message."""
    value = next((k.value for k in call.keywords if k.arg == "match"), ast.Constant(None))
    return not isinstance(value, ast.Constant) or value.value not in _MATCHES_ANYTHING


def _read_afterwards(function: ast.AST, block: ast.stmt, name: ast.expr | None) -> bool:
    """Whether the caught error is read after its block, before the name is bound again."""
    if not isinstance(name, ast.Name):
        return False
    end = block.end_lineno or block.lineno
    later = [
        (node.lineno, node.col_offset, isinstance(node.ctx, ast.Load))
        for node in ast.walk(function)
        if isinstance(node, ast.Name) and node.id == name.id and node.lineno > end
    ]
    return min(later, default=(0, 0, False))[2]


def _tool_error_blocks(function: ast.AST) -> Iterator[tuple[ast.stmt, ast.Call, ast.expr | None]]:
    blocks = (node for node in ast.walk(function) if isinstance(node, ast.With | ast.AsyncWith))
    for block in blocks:
        for item in block.items:
            if _expects_tool_error(item.context_expr):
                yield block, item.context_expr, item.optional_vars


def _unpinned(source: str) -> list[int]:
    """Lines of `pytest.raises(ToolError)` that pin nothing about the reason."""
    functions = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]
    return sorted(
        {
            call.lineno
            for function in functions
            for block, call, caught in _tool_error_blocks(function)
            if not (_says_why(call) or _read_afterwards(function, block, caught))
        }
    )


@pytest.mark.parametrize(
    ("body", "lines"),
    [
        ("with pytest.raises(ToolError):\n        run()", [2]),
        ("with pytest.raises(ToolError) as caught:\n        run()", [2]),
        ("with pytest.raises((ToolError, OSError)):\n        run()", [2]),
        ("with pytest.raises(ToolError, match='why'):\n        run()", []),
        (
            "with pytest.raises(ToolError) as c:\n        run()\n    assert 'why' in str(c.value)",
            [],
        ),
        ("with pytest.raises(ValueError):\n        run()", []),
        ("with pytest.raises(ToolError, match=''):\n        run()", [2]),
        ("with pytest.raises(ToolError, match='.*'):\n        run()", [2]),
        ("with pytest.raises(ToolError, match=None):\n        run()", [2]),
        # An earlier block's read of the same name says nothing about this one.
        (
            "with pytest.raises(ValueError) as c:\n        run()\n    str(c.value)\n"
            "    with pytest.raises(ToolError) as c:\n        run()",
            [5],
        ),
        (
            "with pytest.raises(ToolError) as c:\n        run()\n"
            "    with pytest.raises(ToolError) as c:\n        run()\n    str(c.value)",
            [2],
        ),
    ],
)
def test_the_scan_finds_only_the_unpinned_shape(body: str, lines: list[int]) -> None:
    assert _unpinned(f"def test_x():\n    {body}\n") == lines


def test_no_test_expects_a_tool_error_without_its_reason() -> None:
    found = [
        f"{path.relative_to(_TESTS)}:{line}"
        for path in sorted(_TESTS.rglob("test_*.py"))
        for line in _unpinned(path.read_text(encoding="utf-8"))
    ]
    assert found == []
