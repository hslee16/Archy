"""Every test that expects a `ToolError` also says which refusal (#2005).

Both mcp majors turn any exception raised inside a tool into a `ToolError`, so a
bare `pytest.raises(ToolError)` passes on a crash exactly as on the refusal.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

_TESTS = Path(__file__).parent


def _expects_tool_error(call: ast.Call) -> bool:
    func = call.func
    if not (isinstance(func, ast.Attribute) and func.attr == "raises" and call.args):
        return False
    return any(
        isinstance(node, ast.Name) and node.id == "ToolError" for node in ast.walk(call.args[0])
    )


def _read_names(tree: ast.AST) -> set[str]:
    return {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }


def _unpinned(source: str) -> list[int]:
    """Lines of `pytest.raises(ToolError)` that pin nothing about the reason."""
    lines: list[int] = []
    for function in ast.walk(ast.parse(source)):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        read = _read_names(function)
        for node in ast.walk(function):
            if not isinstance(node, ast.With | ast.AsyncWith):
                continue
            for item in node.items:
                call = item.context_expr
                if not (isinstance(call, ast.Call) and _expects_tool_error(call)):
                    continue
                if any(keyword.arg == "match" for keyword in call.keywords):
                    continue
                caught = item.optional_vars
                if isinstance(caught, ast.Name) and caught.id in read:
                    continue
                lines.append(call.lineno)
    return sorted(set(lines))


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
