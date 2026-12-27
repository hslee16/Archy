"""A forbid rule naming a layer with no patterns cannot fail, so it is unverifiable (#1223)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.contracts import run_contracts
from archy.mcp import create_server
from tests.mcp_helpers import call_tool as _call_tool

_FULL = '["app.infra.**"]'


def _project(tmp_path: Path, domain: str, infra: str) -> Path:
    for pkg in ("app", "app/infra", "app/domain"):
        (tmp_path / pkg).mkdir(parents=True, exist_ok=True)
        (tmp_path / pkg / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "archy.yaml").write_text(
        f"layers:\n  domain: {{modules: {domain}}}\n  infra: {{modules: {infra}}}\n"
        "forbid:\n  - {from: domain, to: infra}\n",
        encoding="utf-8",
    )
    return tmp_path


_EMPTY_SOURCE = ("[]", _FULL)
_EMPTY_TARGET = ('["app.domain.**"]', "[]")
_FULL_BOTH = ('["app.domain.**"]', _FULL)


@pytest.mark.filterwarnings("ignore:deriving transitive contracts")
@pytest.mark.parametrize("sides", [_EMPTY_SOURCE, _EMPTY_TARGET], ids=["source", "target"])
def test_empty_side_is_unverifiable_on_every_surface(tmp_path: Path, sides: tuple[str, str]):
    project = _project(tmp_path, *sides)
    dumped = run_contracts(project).model_dump()
    assert dumped["contracts"][0]["matched_nothing"] is True
    assert dumped["unverifiable"] == 1
    assert dumped["verified"] is False

    cli = CliRunner().invoke(main, ["contracts", str(project), "--format", "json"])
    assert cli.exit_code == 1, cli.output
    payload = json.loads(cli.stdout)
    assert payload["contracts"][0]["matched_nothing"] is True
    assert payload["verified"] is False

    text = CliRunner().invoke(main, ["contracts", str(project)])
    assert "could not have failed" in text.stdout
    assert "OK domain" not in text.stdout

    _c, wire = _call_tool(create_server(), "archy_check", {"path": str(project), "contracts": True})
    assert isinstance(wire, dict)
    assert wire["result"]["contracts"]["verified"] is False


@pytest.mark.filterwarnings("ignore:deriving transitive contracts")
def test_control_populated_layers_still_verify(tmp_path: Path):
    """The fixture reaches the non-empty branch, so the cases above are the empty one."""
    dumped = run_contracts(_project(tmp_path, *_FULL_BOTH)).model_dump()
    assert dumped["contracts"][0]["matched_nothing"] is False
    assert dumped["unverifiable"] == 0
    assert dumped["verified"] is True


def test_an_unpopulated_optional_field_is_not_a_failure_to_match(tmp_path: Path):
    """A kept `layers` contract with no `containers:` governs fine; only required fields count."""
    for pkg, source in (("pkg", ""), ("pkg/hi", "import pkg.lo\n"), ("pkg/lo", "")):
        (tmp_path / pkg).mkdir(parents=True, exist_ok=True)
        (tmp_path / pkg / "__init__.py").write_text(source, encoding="utf-8")
    (tmp_path / ".importlinter").write_text(
        "[importlinter]\nroot_package = pkg\n"
        "[importlinter:contract:l]\nname = l\ntype = layers\nlayers =\n    pkg.hi\n    pkg.lo\n",
        encoding="utf-8",
    )
    contract = run_contracts(tmp_path).model_dump()["contracts"][0]
    assert contract["kept"] is True
    assert contract["matched_nothing"] is False
