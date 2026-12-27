"""`check --contracts` and `brief --contracts` say which rules they ran (#1282)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from tests.cli_helpers import _write_transitive_violation_project
from tests.mcp_helpers import call_tool

pytest.importorskip("importlinter")

# Kept whatever the code does here: `api` imports nothing. So the run passes while
# the `forbid: store -> api` rule in archy.yaml is broken transitively.
_OTHER_RULES = """\
[importlinter]
root_package = top

[importlinter:contract:other]
name = api not store
type = forbidden
source_modules = top.api
forbidden_modules = top.store
"""


def _project(tmp_path: Path, *, importlinter: bool) -> Path:
    root = _write_transitive_violation_project(tmp_path, store_pattern="top.store.**")
    if importlinter:
        (root / ".importlinter").write_text(_OTHER_RULES)
    return root


def _cli(root: Path, command: str) -> dict:
    result = CliRunner().invoke(main, [command, str(root), "--contracts", "--format", "json"])
    return json.loads(result.stdout)


def _mcp(root: Path, tool: str) -> dict:
    _, structured = call_tool(create_server(), tool, {"path": str(root), "contracts": True})
    assert structured is not None
    return structured.get("result", structured)


@pytest.mark.parametrize(
    "payload_of",
    [
        lambda root: _cli(root, "check"),
        lambda root: _cli(root, "brief"),
        lambda root: _mcp(root, "archy_check"),
        lambda root: _mcp(root, "archy_brief"),
    ],
    ids=["cli-check", "cli-brief", "mcp-check", "mcp-brief"],
)
def test_forbid_rules_another_config_replaced_are_not_claimed_checked(tmp_path, payload_of):
    root = _project(tmp_path, importlinter=True)

    payload = payload_of(root)

    # The other config's contract really ran and held: that is the trap.
    assert payload["contracts"]["verified"] is True
    assert payload["contracts"]["source"] == str(root.resolve() / ".importlinter")
    assert payload["contracts"]["derived_from_archy_yaml"] is False
    assert payload["transitive_checked"] is False
    assert "1 forbid rule declared" in payload["transitive_unverified_reason"]
    assert ".importlinter" in payload["transitive_unverified_reason"]


@pytest.mark.parametrize(
    "payload_of",
    [lambda root: _cli(root, "check"), lambda root: _mcp(root, "archy_check")],
    ids=["cli", "mcp"],
)
def test_contracts_derived_from_the_forbid_rules_are_claimed_checked(tmp_path, payload_of):
    root = _project(tmp_path, importlinter=False)

    payload = payload_of(root)

    assert payload["contracts"]["derived_from_archy_yaml"] is True
    assert payload["contracts"]["source"] == str(root.resolve() / "archy.yaml")
    assert payload["transitive_checked"] is True
    assert payload["transitive_unverified_reason"] is None


@pytest.mark.parametrize("command", ["check", "brief"])
def test_the_text_output_names_the_config_and_the_rules_left_out(tmp_path, command):
    root = _project(tmp_path, importlinter=True)

    result = CliRunner().invoke(main, [command, str(root), "--contracts"])

    assert f"# contracts from {root.resolve() / '.importlinter'}" in result.output
    assert "# not verified: 1 forbid rule declared" in result.output


def test_an_explicit_config_outside_the_project_keeps_its_roots(tmp_path: Path):
    """`roots:` belongs to the scanned project, not to the config's directory (#1587)."""
    # One repository around both: the MCP surface takes no path from outside it.
    (tmp_path / ".git").mkdir()
    (tmp_path / "proj").mkdir()
    root = _project(tmp_path / "proj", importlinter=False)
    (root / "tools").mkdir()
    config = tmp_path / "cfg" / "archy.yaml"
    config.parent.mkdir()
    config.write_text((root / "archy.yaml").read_text() + "roots: [tools]\n")

    _, wire = call_tool(
        create_server(),
        "archy_check",
        {"path": str(root), "config_path": str(config), "contracts": True},
    )

    assert wire is not None
    assert wire.get("result", wire)["transitive_checked"] is True
