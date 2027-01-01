"""An empty `path` names no project, so every tool refuses it (#1956)."""

import asyncio
from pathlib import Path

import pytest

from archy.mcp import create_server
from tests.mcp_helpers import call_tool

# A placeholder for each required argument besides `path`.
_PLACEHOLDERS = {"array": ["a"], "string": "a", "integer": 1}


def _tools() -> dict[str, dict]:
    listed = asyncio.run(create_server().list_tools())
    return {t.name: t.model_dump(by_alias=True)["inputSchema"] for t in listed}


@pytest.mark.parametrize("path", ["", "  "])
def test_every_tool_refuses_an_empty_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str
):
    (tmp_path / "a.py").write_text("")
    monkeypatch.chdir(tmp_path)
    tools = _tools()
    assert len(tools) > 10

    for name, schema in tools.items():
        arguments = {
            key: _PLACEHOLDERS[schema["properties"][key].get("type", "string")]
            for key in schema.get("required", [])
        }
        with pytest.raises(Exception, match=r"path is empty|does not exist") as refused:
            call_tool(create_server(), name, arguments | {"path": path})
        assert "path is empty" in str(refused.value), name

    assert not (tmp_path / ".archy").exists()
