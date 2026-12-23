"""A block an older archy wrote is reported, with the tools that are gone (#1259)."""

from __future__ import annotations

import os
import shlex
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import __version__
from archy.cli import main
from archy.install import all_adapters, get_adapter, stale
from archy.install.adapters import claude
from archy.install.base import (
    INSTRUCTIONS_BEGIN,
    INSTRUCTIONS_END,
    instructions_block,
    remove_instructions,
    upsert_instructions,
)
from archy.install.stale import stale_block_notes

_OLD = f"{INSTRUCTIONS_BEGIN}\nCall `archy_hotspots` then `archy_impact`.\n{INSTRUCTIONS_END}\n"


@pytest.fixture
def project(tmp_path: Path, simulate_os) -> Path:
    simulate_os("linux")
    root = tmp_path / "project"
    root.mkdir()
    return root


def _claude_print_config(project: Path):
    args = ["install", "--print-config", "claude", "--location", "local"]
    return CliRunner().invoke(main, [*args, "--project-root", str(project)])


@pytest.mark.parametrize("command", ["index status", "install --print-config"])
def test_both_commands_report_an_old_block_and_the_missing_tool(project: Path, command: str):
    (project / "CLAUDE.md").write_text(_OLD)

    if command == "index status":
        result = CliRunner().invoke(main, ["index", "status", str(project)])
    else:
        result = _claude_print_config(project)

    assert result.exit_code == 0, result.output
    (note,) = [line for line in result.stderr.splitlines() if line.startswith("note:")]
    assert f"{project / 'CLAUDE.md'}: the archy block is out of date" in note
    assert "does not have: archy_hotspots." in note  # not archy_impact, which exists
    command = f"--target claude --location local --no-permissions --project-root {project}`"
    assert f"rewrite it with `archy install {command}" in note
    assert "note:" not in result.stdout


@pytest.mark.parametrize(
    "text",
    [
        instructions_block(),
        instructions_block().replace(__version__, "0.1.0"),
        instructions_block().replace("\n", "\r\n"),
        "\ufeff" + instructions_block(),
        "# mine, naming archy_hotspots outside any block\n",
    ],
    ids=["current", "same text, older stamp", "crlf", "bom", "no block"],
)
def test_a_block_with_the_current_text_is_not_reported(project: Path, text: str):
    (project / "CLAUDE.md").write_bytes(text.encode())

    assert stale_block_notes(all_adapters(), project) == []


def test_a_home_file_names_its_writer_and_says_delete(project: Path, tmp_path: Path):
    path = tmp_path / "home" / ".claude" / "CLAUDE.md"
    path.parent.mkdir(parents=True)
    path.write_text(_OLD.replace("Call", "<!-- archy:version 0.62.0 -->\nCall"))

    (note,) = stale_block_notes(all_adapters(), project)

    assert "(written by archy 0.62.0)" in note
    # Never an install command: a global install registers archy for every project.
    assert note.endswith("Delete the block.")
    assert "archy install" not in note


def test_an_unstamped_block_is_still_replaced_and_removed():
    existing = f"top\n\n{_OLD}bottom\n"

    assert upsert_instructions(existing) == f"top\n\n{instructions_block()}bottom\n"
    assert remove_instructions(existing) == "top\nbottom\n"


def test_the_written_block_carries_this_version():
    assert f"\n<!-- archy:version {__version__} -->\n" in instructions_block()


def test_the_suggested_command_clears_the_note(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # A command that lost its --project-root would install into the working directory.
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    (project / "CLAUDE.md").write_text(_OLD)
    assert CliRunner().invoke(main, ["index", "status", str(project)]).exit_code == 0
    (note,) = stale_block_notes(all_adapters(), project)
    command = shlex.split(note.split("`")[1])

    result = CliRunner().invoke(main, [*command[1:], "--yes"])

    assert result.exit_code == 0, result.output
    assert stale_block_notes(all_adapters(), project) == []
    assert not (project / ".claude" / "settings.json").exists()  # no permissions added


def test_two_blocks_say_to_delete_one(project: Path):
    (project / "CLAUDE.md").write_text(f"{_OLD}mine\n{_OLD}")

    (note,) = stale_block_notes(all_adapters(), project)

    assert "The file has 2 blocks: delete all but one" in note


def test_a_claude_plugin_user_is_told_about_a_project_block(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(claude.ClaudeAdapter, "plugin_installed", lambda self: True)
    (project / "CLAUDE.md").write_text(_OLD)

    (note,) = stale_block_notes([get_adapter("claude")], project)

    assert note.endswith(
        "out of date; it names tools this server does not have: archy_hotspots. Delete the block."
    )


def test_an_unreadable_client_directory_does_not_fail_index_status(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    def denied(self, *args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(claude.ClaudeAdapter, "plan", denied)

    result = CliRunner().invoke(main, ["index", "status", str(project)])

    assert result.exit_code == 0, result.output


def test_one_file_reached_by_two_names_is_noted_once(project: Path):
    (project / "CLAUDE.md").write_text(_OLD)
    (project / "AGENTS.md").symlink_to(project / "CLAUDE.md")

    assert len(stale_block_notes(all_adapters(), project)) == 1


def test_trailing_spaces_are_not_a_change(project: Path):
    block = instructions_block()
    text = block.replace("\n", "  \n")
    assert "  \n## archy" in text  # body lines carry the spaces, not only markers
    (project / "CLAUDE.md").write_text(text)

    assert stale_block_notes(all_adapters(), project) == []


def test_install_keeps_an_older_stamp_when_the_text_is_the_same():
    older = instructions_block().replace(__version__, "0.1.0")

    assert upsert_instructions(f"top\n\n{older}") == f"top\n\n{older}"


def test_a_shared_file_names_every_target_that_writes_it(project: Path):
    (project / "AGENTS.md").write_text(_OLD)
    adapters = [get_adapter("codex"), get_adapter("opencode")]

    (note,) = stale_block_notes(adapters, project)

    assert "`archy install --target TARGET " in note
    assert "with TARGET one of codex, opencode" in note


def test_a_newer_archys_block_says_to_upgrade(project: Path):
    block = _OLD.replace("Call", "<!-- archy:version 999.0.0 -->\nCall")
    (project / "CLAUDE.md").write_text(block)

    (note,) = stale_block_notes(all_adapters(), project)

    assert note.endswith(f"written by archy 999.0.0, newer than this {__version__}. Upgrade archy.")
    assert "archy install" not in note


def test_versions_are_compared_as_numbers(project: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(stale, "__version__", "0.9.0")
    (project / "CLAUDE.md").write_text(_OLD.replace("Call", "<!-- archy:version 0.10.0 -->\nCall"))

    (note,) = stale_block_notes(all_adapters(), project)

    assert "Upgrade archy" in note


def test_a_byte_order_mark_gets_no_command(project: Path):
    (project / "CLAUDE.md").write_text("\ufeff" + _OLD)

    (note,) = stale_block_notes(all_adapters(), project)

    assert note.endswith("byte order mark, so delete the block.")


def test_a_broken_marker_is_not_read_as_clean(project: Path):
    (project / "CLAUDE.md").write_text(f"{INSTRUCTIONS_BEGIN}\nCall `archy_hotspots`.\n")

    (note,) = stale_block_notes(all_adapters(), project)

    assert f"{project / 'CLAUDE.md'}: the archy block could not be checked: " in note


def test_a_file_that_is_not_utf8_is_left_alone(project: Path):
    (project / "CLAUDE.md").write_bytes(b"\xff\xfe not utf-8")

    assert stale_block_notes(all_adapters(), project) == []


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs FIFOs")
def test_a_fifo_at_a_rules_path_is_not_read(project: Path, monkeypatch: pytest.MonkeyPatch):
    os.mkfifo(project / "CLAUDE.md")

    def read_text(self, *args, **kwargs):
        assert self.name != "CLAUDE.md", "reading a FIFO blocks for ever"
        raise FileNotFoundError(self)

    monkeypatch.setattr(Path, "read_text", read_text)

    assert stale_block_notes([get_adapter("claude")], project) == []


def test_a_stale_block_after_a_current_one_is_reported(project: Path):
    (project / "CLAUDE.md").write_text(f"{instructions_block()}{_OLD}")

    (note,) = stale_block_notes(all_adapters(), project)

    assert "does not have: archy_hotspots." in note
    assert "The file has 2 blocks" in note


def test_the_project_root_is_absolute_and_quoted(project: Path, monkeypatch: pytest.MonkeyPatch):
    root = project / "with space"
    root.mkdir()
    (root / "CLAUDE.md").write_text(_OLD)
    monkeypatch.chdir(project)

    (note,) = stale_block_notes(all_adapters(), Path("with space"))

    assert f"--project-root '{root.resolve()}'`" in note
