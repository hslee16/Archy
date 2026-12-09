"""Layers contracts must serialize on every CLI JSON and MCP surface (#1220)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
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


def test_layers_undeclared_modules_order_is_stable_across_hash_seeds(tmp_path: Path) -> None:
    """undeclared_modules is a set in import-linter; its JSON order must not follow the seed."""
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    for name in ["a", "b"] + [f"extra{i}" for i in range(8)]:
        (pkg / name).mkdir()
        (pkg / name / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / ".importlinter").write_text(
        "[importlinter]\nroot_package = pkg\n"
        "[importlinter:contract:layers]\nname = L\ntype = layers\n"
        "containers = pkg\nexhaustive = true\nlayers =\n    a\n    b\n",
        encoding="utf-8",
    )
    orders = set()
    for seed in ("0", "1", "2", "3"):
        out = subprocess.run(
            [sys.executable, "-m", "archy", "contracts", str(tmp_path), "--format", "json"],
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        modules = json.loads(out.stdout)["contracts"][0]["metadata"]["undeclared_modules"]
        orders.add(tuple(modules))
    assert len(orders) == 1, orders
    assert list(next(iter(orders))) == sorted(next(iter(orders)))
    assert len(next(iter(orders))) == 8
