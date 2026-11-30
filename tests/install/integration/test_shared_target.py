"""Two clients whose config files are one file both keep their change (#1048).

Every adapter's changes used to be rendered from the file as it was before the
run, so the second write replaced the first.
"""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.install import InstallError, Scope, resolve_targets, run_install, run_uninstall
from archy.install.runner import preview_config
from archy.install.writer import PendingWrites, RealWriteSystem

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


@pytest.fixture
def linked_settings(tmp_path):
    """Claude's own two files are one: `.claude/settings.json` links to `.mcp.json`."""
    (tmp_path / ".mcp.json").write_text(json.dumps(USERS))
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").symlink_to(tmp_path / ".mcp.json")
    return tmp_path


def test_two_actions_of_one_client_both_land_in_a_shared_file(linked_settings):
    _install(linked_settings, "claude")

    config = _config(linked_settings)
    assert "archy" in config["mcpServers"]
    assert config["permissions"]["allow"]
    assert config["keep"] is True


def test_both_actions_of_one_client_are_uninstalled_from_a_shared_file(linked_settings):
    _install(linked_settings, "claude")
    installed = _config(linked_settings)
    assert installed["mcpServers"] and installed["permissions"]["allow"]

    _uninstall(linked_settings, "claude")

    config = _config(linked_settings)
    assert "archy" not in json.dumps(config)
    assert config["keep"] is True


def test_a_link_that_differs_only_in_case_is_the_same_file(tmp_path):
    """macOS and Windows resolve `Settings.json` to `settings.json`."""
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".gemini").mkdir()
    shared = tmp_path / ".claude" / "settings.json"
    shared.write_text(json.dumps(USERS))
    spelled = tmp_path / ".claude" / "Settings.json"
    if not spelled.exists():
        pytest.skip("case-sensitive filesystem: these are two names")
    (tmp_path / ".gemini" / "settings.json").symlink_to(spelled)

    _install(tmp_path, "claude,gemini")

    config = json.loads(shared.read_text())
    assert config["permissions"]["allow"]
    assert "archy" in config["mcpServers"]
    assert config["keep"] is True


@pytest.mark.parametrize("target", ["claude,gemini", "gemini,claude"])
def test_a_file_not_yet_there_is_shared_through_a_folder_link_differing_in_case(tmp_path, target):
    (tmp_path / ".claude").mkdir()
    if not (tmp_path / ".Claude").exists():
        pytest.skip("case-sensitive filesystem: these are two names")
    (tmp_path / ".gemini").symlink_to(".Claude")
    shared = tmp_path / ".claude" / "settings.json"
    assert not shared.exists()

    _install(tmp_path, target)

    config = json.loads(shared.read_text())
    assert config["permissions"]["allow"]
    assert "archy" in config["mcpServers"]


def test_two_files_differing_only_in_case_stay_apart(tmp_path):
    """Names that differ only in case share a change only if they are one file.

    Neither exists here, so there is nothing to prove they are, on any disk.
    """
    pending = PendingWrites(RealWriteSystem())

    pending.write_text(tmp_path / "a.json", "changed")

    assert pending.read_text(tmp_path / "A.json") is None


def test_the_latest_change_is_read_whichever_case_wrote_it(tmp_path):
    lower, upper = tmp_path / "a.json", tmp_path / "A.json"
    lower.write_text("on disk")
    if not upper.exists():
        pytest.skip("case-sensitive filesystem: these are two names")
    pending = PendingWrites(RealWriteSystem())

    pending.write_text(lower, "first")
    pending.write_text(upper, "second")

    assert pending.read_text(lower) == "second"


_OWNED = {"cursor": ".cursor/rules/archy.mdc", "continue": ".continue/rules/archy.md"}


def _link_agents_to(project, owned: str):
    """`AGENTS.md` (codex's file) is a link to a rules file archy owns."""
    target = project / _OWNED[owned]
    target.parent.mkdir(parents=True)
    target.write_text("mine\n")
    (project / "AGENTS.md").symlink_to(target)
    return target


@pytest.mark.parametrize("owned", ["cursor", "continue"])
@pytest.mark.parametrize("order", ["{},codex", "codex,{}"])
def test_uninstall_keeps_text_reached_through_a_link_to_an_owned_file(tmp_path, owned, order):
    target = _link_agents_to(tmp_path, owned)
    _install(tmp_path, order.format(owned))
    assert "archy:begin" in target.read_text()

    _uninstall(tmp_path, order.format(owned))

    assert target.read_text() == "mine\n"
    assert (tmp_path / "AGENTS.md").read_text() == "mine\n"


@pytest.mark.parametrize("owned", ["cursor", "continue"])
def test_an_owned_file_holding_only_the_block_is_still_deleted(tmp_path, owned):
    _install(tmp_path, owned)
    target = tmp_path / _OWNED[owned]
    assert target.is_file()

    _uninstall(tmp_path, owned)

    assert not target.exists()


@pytest.mark.parametrize("owned", ["cursor", "continue"])
def test_an_owned_file_the_user_rewrote_is_left_alone(tmp_path, owned):
    _install(tmp_path, owned)
    target = tmp_path / _OWNED[owned]
    target.write_text("all mine now\n")

    _uninstall(tmp_path, owned)

    assert target.read_text() == "all mine now\n"


def test_print_config_previews_a_shared_file_with_both_changes(linked_settings):
    """`--print-config` used to render each action against the disk alone (#1075)."""
    previews = preview_config("claude", Scope.LOCAL, project_root=linked_settings)
    shared = [p for p in previews if p.path.name in (".mcp.json", "settings.json")]
    assert len(shared) == 2

    _install(linked_settings, "claude")

    final = json.loads(shared[-1].rendered)
    assert final == _config(linked_settings)
    assert final["mcpServers"] and final["permissions"]["allow"]


def test_print_config_still_hides_the_users_lines_in_a_shared_file(linked_settings):
    """What an earlier action added counts as already there, and so do the user's keys."""
    result = CliRunner().invoke(
        main,
        [
            "install",
            "--print-config",
            "claude",
            "--location",
            "local",
            "--project-root",
            str(linked_settings),
        ],
    )

    assert result.exit_code == 0, result.output
    assert "keep" not in result.output
    assert result.output.count('"command": "uvx"') == 1
    assert "mcp__archy__archy_score" in result.output
    assert _config(linked_settings) == USERS  # nothing written
