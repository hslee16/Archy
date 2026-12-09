"""Layers contracts must serialize on every CLI JSON and MCP surface (#1220)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from tests.mcp_helpers import call_tool


@pytest.fixture(params=[True, False], ids=["kept", "broken"])
def layers_project(tmp_path: Path, request: pytest.FixtureRequest) -> tuple[Path, bool]:
    kept = request.param
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    for name, source in (
        ("a", "import pkg.b\n"),
        ("b", "" if kept else "import pkg.a\n"),
    ):
        subpackage = pkg / name
        subpackage.mkdir()
        (subpackage / "__init__.py").write_text(source, encoding="utf-8")
    (tmp_path / ".importlinter").write_text(
        "[importlinter]\n"
        "root_package = pkg\n"
        "[importlinter:contract:layers]\n"
        "name = a above b\n"
        "type = layers\n"
        "layers =\n"
        "    pkg.a\n"
        "    pkg.b\n",
        encoding="utf-8",
    )
    (tmp_path / "archy.yaml").write_text(
        "layers:\n  a: {modules: [pkg.a.**]}\n  b: {modules: [pkg.b.**]}\nforbid: []\n",
        encoding="utf-8",
    )
    return tmp_path, kept


def _assert_layers_payload(payload: dict, kept: bool) -> None:
    assert payload["kept"] == int(kept)
    assert payload["broken"] == int(not kept)
    assert payload["verified"] is kept
    (contract,) = payload["contracts"]
    assert contract["name"] == "a above b"
    assert contract["kept"] is kept
    metadata = contract["metadata"]
    assert metadata["undeclared_modules"] == []
    if kept:
        assert metadata["invalid_dependencies"] == []
    else:
        (dependency,) = metadata["invalid_dependencies"]
        assert dependency["importer"] == "pkg.b"
        assert dependency["imported"] == "pkg.a"
        (route,) = dependency["routes"]
        assert route["chain"] == [{"importer": "pkg.b", "imported": "pkg.a", "line_numbers": [1]}]


@pytest.mark.parametrize("command", ["contracts", "check", "brief"])
def test_layers_contract_cli_json(layers_project: tuple[Path, bool], command: str) -> None:
    root, kept = layers_project
    args = [command, str(root), "--format", "json"]
    if command != "contracts":
        args.append("--contracts")
    result = CliRunner().invoke(main, args)

    payload = json.loads(result.output)
    assert result.exit_code == (int(not kept) if command == "contracts" else 0), result.output
    _assert_layers_payload(payload if command == "contracts" else payload["contracts"], kept)


@pytest.mark.parametrize("tool", ["archy_check", "archy_brief"])
def test_layers_contract_mcp_json(layers_project: tuple[Path, bool], tool: str) -> None:
    root, kept = layers_project
    content, wire = call_tool(create_server(), tool, {"path": str(root), "contracts": True})

    assert isinstance(wire, dict)
    payload = json.loads(json.dumps(wire))
    result = payload["result"] if tool == "archy_check" else payload
    _assert_layers_payload(result["contracts"], kept)
    text_payload = json.loads(content[0].text)
    _assert_layers_payload(text_payload["contracts"], kept)
