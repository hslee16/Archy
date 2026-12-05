"""Derived transitive contracts come from the config the check used (#1222).

The fallback used to read `PATH/archy.yaml` whatever `--config` named, and so
certified another file's rules as verified. Each config here forbids a
different pair, so the contract NAME says which file was read.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from tests.mcp_helpers import call_tool

pytest.importorskip("importlinter")

pytestmark = pytest.mark.filterwarnings("ignore:deriving transitive contracts")

ROOT_RULE = "domain layer must not reach api layer"
STRICT_RULE = "api layer must not reach infra layer"


def _config(source: str, target: str, *, api: str = "relay.api") -> str:
    return (
        f"layers:\n  api: {{modules: ['{api}.**']}}\n"
        "  domain: {modules: ['relay.domain.**']}\n"
        "  infra: {modules: ['relay.infra.**']}\n"
        f"forbid:\n  - {{from: {source}, to: {target}}}\n"
    )


def _project(root: Path, *, under: str = "") -> Path:
    """`relay` where api reaches infra only THROUGH domain, under `root/under`.

    `archy.yaml` (domain -> api) holds. `configs/strict.yaml` (api -> infra) has
    no direct edge to see and is broken transitively. It sits in its own
    directory so that scanning the config's directory instead of PATH shows.
    """
    package = root / under / "relay"
    for layer in ("api", "domain", "infra"):
        (package / layer).mkdir(parents=True)
        (package / layer / "__init__.py").write_text("")
    (package / "__init__.py").write_text("")
    (package / "api" / "handler.py").write_text("from relay.domain import model\n")
    (package / "domain" / "model.py").write_text("from relay.infra import db\n")
    (package / "infra" / "db.py").write_text("")
    (root / "archy.yaml").write_text(_config("domain", "api"))
    (root / "configs").mkdir()
    (root / "configs" / "strict.yaml").write_text(_config("api", "infra"))
    return root


def _cli_json(*args: str) -> dict:
    return json.loads(CliRunner().invoke(main, [*args, "--format", "json"]).stdout)


def _verdicts(contracts: dict) -> list[tuple[str, bool]]:
    return [(c["name"], c["kept"]) for c in contracts["contracts"]]


def _mcp(tool: str, arguments: dict) -> dict:
    """The wire form, which is `model_dump()` of the tool's payload."""
    _content, wire = call_tool(create_server(), tool, arguments)
    assert isinstance(wire, dict)
    return wire.get("result", wire)


def test_cli_check_derives_contracts_from_the_passed_config(tmp_path: Path):
    root = _project(tmp_path)
    args = ["check", str(root), "--config", str(root / "configs" / "strict.yaml"), "--contracts"]

    payload = _cli_json(*args)
    text = CliRunner().invoke(main, args).stdout

    assert _verdicts(payload["contracts"]) == [(STRICT_RULE, False)]
    assert payload["contracts"]["verified"] is False
    assert STRICT_RULE in text
    assert ROOT_RULE not in text


def test_mcp_check_derives_contracts_from_the_passed_config(tmp_path: Path):
    root = _project(tmp_path)

    result = _mcp(
        "archy_check",
        {"path": str(root), "config_path": "configs/strict.yaml", "contracts": True},
    )

    assert _verdicts(result["contracts"]) == [(STRICT_RULE, False)]
    assert result["contracts"]["verified"] is False


@pytest.mark.parametrize("command", ["check", "brief"])
def test_cli_uses_the_config_discovered_above_path(tmp_path: Path, command: str):
    """PATH holds no archy.yaml of its own; the check walks up and so must this."""
    root = _project(tmp_path, under="app")

    payload = _cli_json(command, str(root / "app"), "--contracts")

    assert _verdicts(payload["contracts"]) == [(ROOT_RULE, True)]
    assert payload["transitive_checked"] is True


@pytest.mark.parametrize("tool", ["archy_check", "archy_brief"])
def test_mcp_uses_the_config_discovered_above_path(tmp_path: Path, tool: str):
    root = _project(tmp_path, under="app")

    result = _mcp(tool, {"path": str(root / "app"), "contracts": True})

    assert _verdicts(result["contracts"]) == [(ROOT_RULE, True)]
    assert result["transitive_checked"] is True


def test_a_derivation_error_names_the_config_it_derived_from(tmp_path: Path):
    root = _project(tmp_path)
    ghost = root / "configs" / "strict.yaml"
    ghost.write_text(_config("api", "infra", api="relay.ghost"))

    error = _cli_json("check", str(root), "--config", str(ghost), "--contracts")["contracts"][
        "error"
    ]

    assert error.startswith("contracts derived from strict.yaml: ")
    assert "Check the layer patterns in strict.yaml " in error


def _package_as_path(tmp_path: Path, *, config_inside: bool) -> Path:
    """PATH is `relay` itself, so its parent is not on the path import-linter uses.

    The scanned code breaks api -> infra; `elsewhere/relay` is a copy that does
    not, so a verdict computed on the copy reads as verified.
    """
    root = _project(tmp_path / "checkout")
    package = root / "relay"
    config = package / "archy.yaml" if config_inside else root / "archy.yaml"
    (root / "archy.yaml").unlink()
    config.write_text(_config("api", "infra"))
    copy = _project(tmp_path / "elsewhere")
    (copy / "relay" / "domain" / "model.py").write_text("")
    return package


def _importable_from_sys_path(monkeypatch: pytest.MonkeyPatch, parent: Path) -> None:
    monkeypatch.syspath_prepend(str(parent))


def _already_imported(monkeypatch: pytest.MonkeyPatch, parent: Path) -> None:
    package = parent / "relay"
    spec = importlib.util.spec_from_file_location(
        "relay", package / "__init__.py", submodule_search_locations=[str(package)]
    )
    assert spec is not None
    monkeypatch.setitem(sys.modules, "relay", importlib.util.module_from_spec(spec))


@pytest.mark.parametrize("shadow", [_importable_from_sys_path, _already_imported])
@pytest.mark.parametrize("config_inside", [False, True], ids=["yaml_above", "yaml_inside"])
def test_another_copy_of_the_package_is_refused_not_verified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, config_inside: bool, shadow
):
    package = _package_as_path(tmp_path, config_inside=config_inside)
    shadow(monkeypatch, tmp_path / "elsewhere")
    arguments = {"path": str(package), "contracts": True}

    results = {
        "cli check": _cli_json("check", str(package), "--contracts"),
        "cli brief": _cli_json("brief", str(package), "--contracts"),
        "mcp check": _mcp("archy_check", arguments),
        "mcp brief": _mcp("archy_brief", arguments),
    }

    for surface, result in results.items():
        assert result["transitive_checked"] is False, surface
        assert "which is not the copy scanned under" in result["contracts"]["error"], surface
        assert not result["contracts"].get("result"), surface
        assert not result["contracts"].get("verified"), surface


def test_standalone_contracts_refuses_another_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    package = _package_as_path(tmp_path, config_inside=True)
    _importable_from_sys_path(monkeypatch, tmp_path / "elsewhere")

    result = CliRunner().invoke(main, ["contracts", str(package)])

    assert result.exit_code == 1
    assert "which is not the copy scanned under" in result.stderr


@pytest.mark.parametrize("config_inside", [False, True], ids=["yaml_above", "yaml_inside"])
def test_the_scanned_copy_importable_from_its_parent_is_analysed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, config_inside: bool
):
    """What an editable install looks like: resolved by import, to the scanned tree."""
    package = _package_as_path(tmp_path, config_inside=config_inside)
    _importable_from_sys_path(monkeypatch, package.parent)

    payload = _cli_json("check", str(package), "--contracts")

    assert _verdicts(payload["contracts"]) == [(STRICT_RULE, False)]


def test_a_copy_that_loses_to_the_scanned_tree_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """The ordinary run: PATH goes first on the path, whatever else is installed."""
    root = _project(tmp_path / "checkout")
    _project(tmp_path / "elsewhere")
    _importable_from_sys_path(monkeypatch, tmp_path / "elsewhere")

    payload = _cli_json("check", str(root), "--contracts")

    assert _verdicts(payload["contracts"]) == [(ROOT_RULE, True)]


def test_the_scanned_copy_reached_through_a_symlink_is_analysed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    package = _package_as_path(tmp_path, config_inside=False)
    link = tmp_path / "link"
    try:
        link.symlink_to(package.parent, target_is_directory=True)
    except OSError:
        pytest.skip("cannot create symlinks here")
    _importable_from_sys_path(monkeypatch, link)

    payload = _cli_json("check", str(package), "--contracts")

    assert _verdicts(payload["contracts"]) == [(STRICT_RULE, False)]
