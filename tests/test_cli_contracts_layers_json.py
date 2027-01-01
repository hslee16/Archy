"""Contract metadata must serialize on CLI JSON and MCP surfaces (#1220, #1383)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from click.testing import CliRunner
from grimp import ImportGraph
from importlinter import Contract, ContractCheck

from archy.cli import main
from archy.contracts import run_contracts
from archy.contracts_models import ContractCheck as ArchyContractCheck
from archy.mcp import create_server
from tests.cli_helpers import _make_two_module_project
from tests.mcp_helpers import call_tool


class FrozenModulesContract(Contract):
    """A registered custom contract exercising top-level frozenset metadata."""

    def check(self, graph: ImportGraph, verbose: bool) -> ContractCheck:
        return ContractCheck(kept=True, metadata={"modules": frozenset(graph.modules)})

    def render_broken_contract(self, check: ContractCheck) -> None:
        pass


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


def test_protected_contract_dataclass_metadata_cli_json(layers_project: tuple[Path, bool]) -> None:
    """Broken protected contracts contain real import-linter dataclasses (#1383)."""
    root, kept = layers_project
    (root / ".importlinter").write_text(
        "[importlinter]\nroot_package = pkg\n"
        "[importlinter:contract:protected]\nname = protect a\ntype = protected\n"
        "protected_modules = pkg.a\nallowed_importers = pkg.a\n",
        encoding="utf-8",
    )

    result = CliRunner().invoke(main, ["contracts", str(root), "--format", "json"])

    assert result.exception is None or isinstance(result.exception, SystemExit), result.exception
    assert result.exit_code == int(not kept), result.output
    payload = json.loads(result.output)
    assert payload["verified"] is kept
    (contract,) = payload["contracts"]
    assert contract["metadata"] == {
        "illegal_imports": []
        if kept
        else [
            {
                "top_level_module": "pkg.a",
                "original_expression": None,
                "illegal_links": [{"importer": "pkg.b", "imported": "pkg.a", "line_numbers": [1]}],
            }
        ]
    }


def test_acyclic_contract_nested_sets_cli_json(layers_project: tuple[Path, bool]) -> None:
    """Cycle breakers nest sets in a dict; summary dataclasses contain frozensets."""
    root, kept = layers_project
    (root / ".importlinter").write_text(
        "[importlinter]\nroot_package = pkg\n"
        "[importlinter:contract:acyclic]\nname = no sibling cycles\n"
        "type = acyclic_siblings\nancestors = pkg\n",
        encoding="utf-8",
    )

    result = CliRunner().invoke(main, ["contracts", str(root), "--format", "json"])

    assert result.exception is None or isinstance(result.exception, SystemExit), result.exception
    assert result.exit_code == int(not kept), result.output
    payload = json.loads(result.output)
    assert payload["verified"] is kept
    metadata = payload["contracts"][0]["metadata"]
    api_result = run_contracts(root)
    api_metadata = api_result.model_dump()["contracts"][0]["metadata"]
    json_metadata = json.loads(api_result.model_dump_json())["contracts"][0]["metadata"]
    assert api_metadata["summaries"] == json_metadata["summaries"]
    assert api_metadata["cycle_breakers_by_package"] == {
        package: {tuple(edge) for edge in edges}
        for package, edges in json_metadata["cycle_breakers_by_package"].items()
    }
    (contract,) = api_result.contracts
    assert contract.model_dump()["metadata"] == api_metadata
    assert contract.model_dump(include={"metadata": {"summaries"}}) == {
        "metadata": {"summaries": api_metadata["summaries"]}
    }
    assert contract.model_dump(exclude={"metadata": {"summaries"}})["metadata"] == {
        "cycle_breakers_by_package": api_metadata["cycle_breakers_by_package"]
    }
    if kept:
        assert metadata == {"cycle_breakers_by_package": {}, "summaries": []}
    else:
        (breaker,) = metadata["cycle_breakers_by_package"]["pkg"]
        # Either direction breaks this two-node cycle; grimp chooses which one.
        assert sorted(breaker) == ["pkg.a", "pkg.b"]
        (summary,) = metadata["summaries"]
        assert summary["package"] == "pkg"
        assert summary["dependencies"] == [
            {"downstream": breaker[0], "upstream": breaker[1], "num_imports": 1}
        ]


def test_opaque_contract_metadata_keeps_its_python_types() -> None:
    opaque = object()
    metadata: dict[str, object] = {
        "nested": {
            "tuple": (1, 2),
            "set": {1, 2},
            "date": date(2026, 12, 31),
            "bytes": b"\xff",
            "object": opaque,
        },
        "visible": "yes",
    }
    contract = ArchyContractCheck(
        name="custom", contract_type="CustomContract", kept=True, metadata=metadata, warnings=()
    )
    assert contract.model_dump()["metadata"] == metadata
    assert contract.model_dump(include={"metadata": {"visible"}}) == {
        "metadata": {"visible": "yes"}
    }
    assert contract.model_dump(mode="json", exclude={"metadata": {"nested"}})["metadata"] == {
        "visible": "yes"
    }


def test_custom_contract_top_level_frozenset_is_sorted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Built-ins only nest frozensets; custom types can return them at the top level."""
    monkeypatch.setenv("ARCHY_ALLOW_CUSTOM_CONTRACT_TYPES", "1")
    root = _make_two_module_project(tmp_path, cyclic=False)
    (root / ".importlinter").write_text(
        "[importlinter]\nroot_package = pkg\ncontract_types =\n"
        "    inventory: tests.test_cli_contracts_layers_json.FrozenModulesContract\n"
        "[importlinter:contract:inventory]\nname = module inventory\ntype = inventory\n",
        encoding="utf-8",
    )

    # Check before Pydantic's JSON serializer can mask an unsorted frozenset.
    (contract,) = run_contracts(root).contracts
    assert contract.metadata["modules"] == ["pkg", "pkg.a", "pkg.b"]

    result = CliRunner().invoke(main, ["contracts", str(root), "--format", "json"])

    assert result.exit_code == 0, result.exception
    payload = json.loads(result.output)
    assert payload["contracts"][0]["metadata"] == {"modules": ["pkg", "pkg.a", "pkg.b"]}
