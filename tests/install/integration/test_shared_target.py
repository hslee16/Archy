"""Two clients whose config files are one file both keep their change (#1048).

Every adapter's changes used to be rendered from the file as it was before the
run, so the second write replaced the first.
"""

from __future__ import annotations

import json

import pytest

from archy.install import InstallError, Scope, resolve_targets, run_install, run_uninstall

USERS = {"keep": True}


@pytest.fixture
def project(tmp_path):
    """`opencode.json` is a link to Claude's `.mcp.json`."""
    (tmp_path / ".mcp.json").write_text(json.dumps(USERS))
    (tmp_path / "opencode.json").symlink_to(tmp_path / ".mcp.json")
    return tmp_path


def _config(project) -> dict:
    return json.loads((project / ".mcp.json").read_text())


def _install(project, target: str) -> None:
    run_install(resolve_targets(target), Scope.LOCAL, project_root=project)


def _uninstall(project, target: str) -> None:
    run_uninstall(resolve_targets(target), Scope.LOCAL, project_root=project)


@pytest.mark.parametrize("target", ["claude,opencode", "opencode,claude"])
def test_one_run_installs_both_entries(project, target):
    _install(project, target)

    config = _config(project)
    assert "archy" in config["mcpServers"]
    assert "archy" in config["mcp"]
    assert config["keep"] is True
    assert (project / "opencode.json").is_symlink()


@pytest.mark.parametrize("target", ["claude,opencode", "opencode,claude"])
def test_one_run_uninstalls_both_entries(project, target):
    _install(project, "claude")
    _install(project, "opencode")
    assert "archy" in _config(project)["mcpServers"]  # the fixture holds both
    assert "archy" in _config(project)["mcp"]

    _uninstall(project, target)

    config = _config(project)
    assert "archy" not in json.dumps(config)
    assert config["keep"] is True


def test_nothing_is_written_when_a_later_client_refuses(project):
    (project / "AGENTS.md").write_text("<!-- archy:begin -->\nunclosed\n")
    before = (project / ".mcp.json").read_text()

    with pytest.raises(InstallError):
        _install(project, "claude,opencode")

    assert (project / ".mcp.json").read_text() == before
