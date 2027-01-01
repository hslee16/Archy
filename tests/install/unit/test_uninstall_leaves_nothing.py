"""Uninstall takes out what install put in: files, directories, keys and layout (#1885)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.install.base import instructions_block
from archy.install.merge import nothing_left
from archy.install.writer import DryRunWriteSystem, RealWriteSystem


@pytest.fixture
def project(simulate_os, tmp_path) -> Path:
    simulate_os("linux")
    root = tmp_path / "project"
    root.mkdir()
    return root


def _run(command: str, project: Path, *more: str, location: str = "local") -> str:
    args = [command, "--location", location, "--project-root", str(project), "--yes", *more]
    result = CliRunner().invoke(main, args, catch_exceptions=False)
    assert result.exit_code == 0, result.output
    return result.output


def _round_trip(project: Path, target: str = "all") -> None:
    _run("install", project, "--target", target)
    _run("uninstall", project, "--target", target)


def _tree(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def test_a_clean_project_is_empty_again_after_install_and_uninstall(project):
    _run("install", project, "--target", "all")
    made = _tree(project)
    # The fixture has to make the leftovers the ticket lists, or this proves nothing.
    assert {".mcp.json", ".codex/config.toml", ".cursor/rules", ".continue/mcpServers"} <= set(made)

    _run("uninstall", project, "--target", "all")

    assert _tree(project) == []


def test_a_global_round_trip_leaves_no_file_and_takes_no_directory(simulate_os, monkeypatch):
    """A directory under home may be the client's own, or one the user named."""
    home = simulate_os("linux").home
    codex_home = home / "work" / "codexhome"
    codex_home.mkdir(parents=True)
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    # From home itself: the project root a local run would use is then home,
    # so only the scope keeps the directories below it.
    monkeypatch.chdir(home)
    for command in ("install", "uninstall"):
        result = CliRunner().invoke(main, [command, "--target", "all", "--yes"])
        assert result.exit_code == 0, result.output
        if command == "install":
            assert (home / ".claude.json").exists()
            assert (codex_home / "config.toml").exists()
            made = {p for p in home.rglob("*") if p.is_dir()}
            assert home / ".cursor" in made

    assert [p for p in home.rglob("*") if p.is_file()] == []
    assert {p for p in home.rglob("*") if p.is_dir()} == made


@pytest.mark.parametrize("scope", ["local", "global"])
def test_a_linked_instruction_file_is_written_through_and_keeps_its_link(
    simulate_os, tmp_path, scope
):
    """The target loses the block and stays empty; a second uninstall is a no-op."""
    home = simulate_os("linux").home
    project = tmp_path / "project"
    project.mkdir()
    if scope == "local":
        link = project / "CLAUDE.md"
        target = project / "store" / "c.md"
    else:
        link = home / ".claude" / "CLAUDE.md"
        target = home / "dotfiles" / "c.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("", encoding="utf-8")
    link.symlink_to(os.path.relpath(target, start=link.parent))
    wanted = os.readlink(link)
    _run("install", project, "--target", "claude", location=scope)
    if scope == "local":
        assert "archy:begin" in target.read_text(encoding="utf-8")
    else:
        # Global install retires instructions, so add the legacy block uninstall removes.
        target.write_text(instructions_block(), encoding="utf-8")

    output = _run("uninstall", project, "--target", "claude", location=scope)

    assert str(link) in [line.strip() for line in output.splitlines() if line.startswith("  ")]
    assert link.is_symlink()
    assert os.readlink(link) == wanted
    assert target.read_text(encoding="utf-8") == ""
    again = _run("uninstall", project, "--target", "claude", location=scope)
    assert again == "Cleaned up 0 file(s):\n"


def test_claude_linked_to_agents_in_the_same_folder_keeps_both_sides(project):
    """With both clients uninstalled, the shared target and Claude's link stay."""
    agents = project / "AGENTS.md"
    agents.write_text("", encoding="utf-8")
    claude = project / "CLAUDE.md"
    claude.symlink_to(agents.name)
    _run("install", project, "--target", "claude,codex")
    assert "archy:begin" in agents.read_text(encoding="utf-8")

    _run("uninstall", project, "--target", "claude,codex")

    assert claude.is_symlink()
    assert claude.readlink() == Path("AGENTS.md")
    assert agents.read_text(encoding="utf-8") == ""


@pytest.mark.parametrize("scope", ["local", "global"])
def test_a_linked_config_is_written_through_and_keeps_its_link(simulate_os, tmp_path, scope):
    """Deleting the link would leave archy's entry in the file it points at."""
    home = simulate_os("linux").home
    project = tmp_path / "project"
    base = project if scope == "local" else home
    store = base / "dotfiles" / "mcp.json"
    link = base / ".cursor" / "mcp.json"
    store.parent.mkdir(parents=True)
    link.parent.mkdir(parents=True)
    store.write_text("{}\n", encoding="utf-8")
    link.symlink_to(store)
    flags = ["--target", "cursor", "--location", scope, "--project-root", str(project), "--yes"]

    for command in ("install", "uninstall"):
        result = CliRunner().invoke(main, [command, *flags], catch_exceptions=False)
        assert result.exit_code == 0, result.output
        if command == "install":
            assert "archy" in store.read_text(encoding="utf-8")

    assert link.is_symlink()
    assert json.loads(store.read_text(encoding="utf-8")) == {"mcpServers": {}}


@pytest.mark.parametrize("scope", ["local", "global"])
def test_a_file_two_clients_reach_one_through_a_link_is_written_for_both(
    simulate_os, tmp_path, monkeypatch, scope
):
    """Claude would delete the emptied file; Cursor's link to it would dangle."""
    home = simulate_os("linux").home
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    base, name = (project, ".mcp.json") if scope == "local" else (home, ".claude.json")
    shared = base / name
    link = base / ".cursor" / "mcp.json"
    link.parent.mkdir(parents=True)
    shared.write_text("{}\n", encoding="utf-8")
    link.symlink_to(shared)
    flags = ["--target", "claude,cursor", "--location", scope, "--yes"]

    for command in ("install", "uninstall"):
        result = CliRunner().invoke(main, [command, *flags], catch_exceptions=False)
        assert result.exit_code == 0, result.output
        if command == "install":
            assert "archy" in shared.read_text(encoding="utf-8")

    assert link.is_symlink()
    assert json.loads(link.read_text(encoding="utf-8")) == {"mcpServers": {}}
    assert not (base / ".cursor" / "rules").exists() or scope == "global"


def _linked_round_trip(project: Path, link: str, target: str, clients: str) -> tuple[Path, Path]:
    """Install then uninstall with ``link`` pointing at ``target``, which starts as `{}`."""
    store, path = project / target, project / link
    store.parent.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    store.write_text("{}\n", encoding="utf-8")
    path.symlink_to(store)
    _run("install", project, "--target", clients)
    assert "archy" in store.read_text(encoding="utf-8")
    _run("uninstall", project, "--target", clients)
    return path, store


@pytest.mark.parametrize(
    ("link", "target", "clients"),
    [
        # The client with the link strips first; the file's own client comes
        # after and is the one that empties it.
        (".claude/settings.json", ".gemini/settings.json", "claude,gemini"),
        # One client's own plan reaches one file twice.
        (".mcp.json", ".claude/settings.json", "claude"),
        (".cursor/mcp.json", ".mcp.json", "cursor,claude"),
        (".cursor/mcp.json", ".mcp.json", "all"),
    ],
)
def test_a_linked_file_keeps_nothing_of_archy_whichever_client_strips_last(
    project, link, target, clients
):
    path, store = _linked_round_trip(project, link, target, clients)

    assert path.is_symlink()
    left = store.read_text(encoding="utf-8")
    assert "archy" not in left
    assert nothing_left(left, ".json")


def test_a_link_that_spells_its_target_in_another_case_is_still_one_file(project):
    (project / ".mcp.json").write_text("{}\n", encoding="utf-8")
    if not (project / ".MCP.JSON").exists():
        pytest.skip("this disk tells the two spellings apart, so they are two files")
    link = project / ".cursor" / "mcp.json"
    link.parent.mkdir()
    link.symlink_to(project / ".MCP.JSON")

    _round_trip(project, "claude,cursor")

    assert link.is_symlink()
    assert "archy" not in link.read_text(encoding="utf-8")


def test_a_relative_project_root_is_cleaned_and_kept(simulate_os, tmp_path, monkeypatch):
    simulate_os("linux")
    (tmp_path / "work" / "project").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "work")
    flags = ["--target", "all", "--location", "local", "--project-root", "project", "--yes"]

    for command in ("install", "uninstall"):
        result = CliRunner().invoke(main, [command, *flags], catch_exceptions=False)
        assert result.exit_code == 0, result.output
        if command == "install":
            assert (tmp_path / "work" / "project" / ".cursor" / "rules").is_dir()

    assert _tree(tmp_path / "work") == ["project"]


FOUR_SPACES = '{\n    "model": "x"\n}\n'
TABS = '{\n\t"model": "x"\n}\n'
NO_FINAL_NEWLINE = '{\n  "model": "x"\n}'


@pytest.mark.parametrize("before", [FOUR_SPACES, TABS, NO_FINAL_NEWLINE])
def test_a_file_that_was_there_comes_back_byte_for_byte(project, before):
    settings = project / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(before, encoding="utf-8")

    _run("install", project, "--target", "claude")
    installed = settings.read_text(encoding="utf-8")
    assert "mcp__archy__" in installed  # install did edit this file
    indent = before.split('"model"')[0].split("\n")[1]
    assert f'\n{indent}"permissions"' in installed  # and in the file's own indent
    _run("uninstall", project, "--target", "claude")

    assert settings.read_text(encoding="utf-8") == before


def test_another_server_keeps_its_file_and_its_indent(project):
    before = json.dumps({"mcpServers": {"other": {"command": "true"}}}, indent=4) + "\n"
    (project / ".mcp.json").write_text(before, encoding="utf-8")

    _round_trip(project, "claude")

    assert (project / ".mcp.json").read_text(encoding="utf-8") == before


def test_the_users_other_permission_keys_keep_the_table(project):
    settings = project / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text('{\n  "permissions": {\n    "deny": [\n      "Bash"\n    ]\n  }\n}\n')

    _round_trip(project, "claude")

    assert json.loads(settings.read_text()) == {"permissions": {"deny": ["Bash"]}}


def test_the_users_own_allow_rule_keeps_the_list(project):
    settings = project / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text('{\n  "permissions": {\n    "allow": [\n      "Bash(ls)"\n    ]\n  }\n}\n')

    _round_trip(project, "claude")

    assert json.loads(settings.read_text()) == {"permissions": {"allow": ["Bash(ls)"]}}


def test_a_toml_comment_keeps_the_codex_file(project):
    config = project / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_text("# my notes\n", encoding="utf-8")

    _round_trip(project, "codex")

    assert config.read_text(encoding="utf-8").strip() == "# my notes"


def test_a_directory_that_still_holds_something_stays(project):
    mine = project / ".cursor" / "rules" / "mine.mdc"
    mine.parent.mkdir(parents=True)
    mine.write_text("my rule\n", encoding="utf-8")

    _round_trip(project, "cursor")

    assert _tree(project) == [".cursor", ".cursor/rules", ".cursor/rules/mine.mdc"]


def test_the_project_directory_itself_is_never_removed(project):
    """Nothing else is in it, so it is empty once uninstall is done, and it stays."""
    _round_trip(project)

    assert project.is_dir()
    assert project.parent.is_dir()


def test_a_dry_run_changes_nothing(project):
    _run("install", project, "--target", "all")
    made = _tree(project)

    _run("uninstall", project, "--target", "all", "--dry-run")

    assert _tree(project) == made


@pytest.mark.parametrize(
    ("text", "suffix", "empty"),
    [
        ("{}", ".json", True),
        ('{"mcpServers": {}}', ".json", True),
        ('{"mcp": {}}', ".json", True),
        ("", ".toml", True),
        (" \n", ".toml", True),
        ("# a comment\n", ".toml", False),
        ('{"mcpServers": {"other": {}}}', ".json", False),
        ('{"mcpServers": {}, "model": "x"}', ".json", False),
        ('{"permissions": {}}', ".json", False),
        ("[]", ".json", False),
        ("not json", ".json", False),
    ],
)
def test_only_an_empty_shell_counts_as_nothing_left(text, suffix, empty):
    assert nothing_left(text, suffix) is empty


def test_only_an_empty_directory_is_removed(tmp_path):
    empty, full = tmp_path / "empty", tmp_path / "full"
    empty.mkdir()
    full.mkdir()
    (full / "file").write_text("x")
    real = RealWriteSystem()

    assert real.remove_empty_dir(empty) is True
    assert real.remove_empty_dir(full) is False
    assert real.remove_empty_dir(tmp_path / "absent") is False
    assert not empty.exists()
    assert (full / "file").exists()


def test_a_dry_run_write_system_removes_no_directory(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()

    assert DryRunWriteSystem().remove_empty_dir(empty) is False
    assert empty.is_dir()
