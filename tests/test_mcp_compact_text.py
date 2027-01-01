"""The text block costs what its data does, on either SDK major (#1967)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from archy.mcp import create_server
from tests.mcp_helpers import call_tool


def _project(root: Path) -> Path:
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "a.py").write_text("def café():\n    return 1\n")
    (root / "pkg" / "b.py").write_text("import pkg.a\n")
    # A name both answers carry, to show it is not escaped.
    (root / "pkg" / "ünï.py").write_text("def g(:\n")
    return root


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        # A bare model, and a union that `structuredContent` wraps in `result`.
        ("archy_conventions", {}),
        ("archy_graph", {"response_format": "full"}),
    ],
)
def test_the_text_block_is_the_data_without_indentation(tmp_path: Path, tool: str, arguments: dict):
    root = _project(tmp_path)

    content, structured = call_tool(create_server(), tool, {"path": str(root)} | arguments)

    assert structured is not None
    (block,) = content
    data = json.loads(block.text)
    assert data == structured.get("result", structured)
    assert block.text == json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    assert "pkg/ünï.py" in block.text
