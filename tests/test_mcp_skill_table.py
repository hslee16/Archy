"""The SKILL tool table must match the MCP tool schemas."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tests.mcp_helpers import _list_tools, _server

ROOT = Path(__file__).resolve().parents[1]
SKILL_PATHS = [
    ROOT / "skills" / "archy" / "SKILL.md",
    ROOT / "plugins" / "claude" / "skills" / "archy" / "SKILL.md",
]
ROW = re.compile(r"^\| (archy_\w+) \| `([^`]+)` \|", re.MULTILINE)
MISSING = object()


def _split_params(signature: str) -> list[str]:
    inside = signature[signature.index("(") + 1 : signature.rindex(")")]
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(inside):
        if char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(inside[start:index].strip())
            start = index + 1
    parts.append(inside[start:].strip())
    return [part for part in parts if part]


def _param(part: str) -> tuple[str, object]:
    name = re.match(r"(\w+)", part).group(1)
    if "=" not in part:
        return name, MISSING
    default = part.rsplit("=", 1)[1].strip()
    try:
        return name, ast.literal_eval(default)
    except (SyntaxError, ValueError):
        return name, MISSING


def _table(path: Path) -> dict[str, dict[str, object]]:
    table: dict[str, dict[str, object]] = {}
    for tool, signature in ROW.findall(path.read_text(encoding="utf-8")):
        assert "..." not in signature, f"{tool} signature is abbreviated"
        table[tool] = dict(_param(part) for part in _split_params(signature))
    return table


def _schemas() -> dict[str, dict]:
    schemas: dict[str, dict] = {}
    for tool in _list_tools(_server()):
        dumped = tool.model_dump(by_alias=True)
        schemas[dumped["name"]] = dumped["inputSchema"].get("properties", {})
    return schemas


def test_skill_table_matches_mcp_schemas() -> None:
    tables = [_table(path) for path in SKILL_PATHS]
    assert tables[0] == tables[1], "the two SKILL copies list different signatures"
    schemas = _schemas()
    assert set(tables[0]) == set(schemas)
    for tool, params in tables[0].items():
        properties = schemas[tool]
        assert set(params) == set(properties), tool
        for name, default in params.items():
            if default is not MISSING and "default" in properties[name]:
                assert default == properties[name]["default"], f"{tool}.{name}"
