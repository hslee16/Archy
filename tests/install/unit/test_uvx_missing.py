"""Install says so when the command it wrote cannot run on this machine (#1883).

Every adapter writes `uvx archy mcp`. With archy from `pip` or `pipx` and no uv,
install used to report success and every client then failed to start the server.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.install import base
from archy.install.merge import mcp_entry_command
from archy.install.registry import adapter_ids

WARNING = (
    "Warning: `uvx` is not on PATH, so the `uvx archy mcp` entry cannot start the server. "
    "Install uv (https://docs.astral.sh/uv/), or change the entry to run an `archy` you "
    "have installed (`archy mcp`: the command `archy`, the one argument `mcp`); a re-run "
    "keeps an entry you changed.\n"
)


def _without_uvx(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base.shutil, "which", lambda _name: None)


def _install(*extra: str):
    return CliRunner().invoke(main, ["install", "--target", "cursor", "--yes", *extra])


def test_install_warns_on_stderr_beside_what_it_wrote(simulate_os, monkeypatch):
    home = simulate_os("linux").home
    _without_uvx(monkeypatch)

    result = _install()

    entry = json.loads((home / ".cursor" / "mcp.json").read_text())["mcpServers"]["archy"]
    assert entry == {"command": "uvx", "args": ["archy", "mcp"]}  # the default is unchanged
    assert result.exit_code == 0
    assert result.stderr == WARNING
    assert result.stdout.startswith("Wrote 1 file(s):\n")
    assert result.stdout.endswith("Restart your agent client(s) to pick up the archy MCP server.\n")


def test_install_says_nothing_more_when_uvx_is_there(simulate_os):
    simulate_os("linux")

    result = _install()

    assert result.exit_code == 0
    assert result.stderr == ""


def test_the_warning_is_about_uvx_and_no_other_command(simulate_os, monkeypatch):
    simulate_os("linux")
    asked: list[str] = []

    def which(name: str) -> str | None:
        asked.append(name)
        return None if name == "uvx" else f"/usr/bin/{name}"

    monkeypatch.setattr(base.shutil, "which", which)

    assert base.unrunnable_entry_note() == WARNING.rstrip("\n")
    assert asked == ["uvx"]


def test_a_preview_and_an_uninstall_do_not_warn(simulate_os, monkeypatch):
    simulate_os("linux")
    _install()
    _without_uvx(monkeypatch)
    runner = CliRunner()

    preview = runner.invoke(main, ["install", "--print-config", "cursor"])
    removed = runner.invoke(main, ["uninstall", "--target", "cursor", "--yes"])

    assert "Warning" not in preview.output
    assert removed.stdout.startswith("Cleaned up 1 file(s):\n")
    assert "Restart" not in removed.stdout
    assert removed.stderr == ""


def _target(agent: str, *extra: str):
    return CliRunner().invoke(main, ["install", "--target", agent, "--yes", *extra])


def _entry_file(installed) -> Path:
    """The file among those install listed that holds the `uvx` entry."""
    listed = [Path(line.strip()) for line in installed.stdout.splitlines() if line[:2] == "  "]
    (holder,) = [path for path in listed if "uvx" in path.read_text()]
    return holder


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text, text  # the fixture edit really applied
    path.write_text(text.replace(old, new))


def _use_my_own_archy(home) -> None:
    _edit(home / ".cursor" / "mcp.json", '"uvx"', '"/opt/tools/not-uvx"')


def test_a_re_run_still_warns_while_the_uvx_entry_is_in_place(simulate_os, monkeypatch):
    simulate_os("linux")
    _without_uvx(monkeypatch)
    _install()

    again = _install()

    assert again.stdout.startswith("Wrote 0 file(s):\n")
    assert again.stderr == WARNING


@pytest.mark.parametrize("agent", adapter_ids())
def test_every_client_warns_until_its_entry_runs_something_else(simulate_os, monkeypatch, agent):
    """Doing what the warning says must end it, for each format an entry is kept in."""
    simulate_os("linux")
    _without_uvx(monkeypatch)

    first = _target(agent)
    assert first.stderr == WARNING
    _edit(_entry_file(first), "uvx", "/opt/tools/not-uvx")
    again = _target(agent)

    assert "left it as it is" in again.stdout  # the fixture reached the kept branch
    assert again.stderr == ""


@pytest.mark.parametrize(
    "kept",
    [
        ("cursor", '"archy",', '"archy@latest",'),
        ("cursor", '"command": "uvx",', '"command": "uvx", "env": {"NO_COLOR": "1"},'),
        ("codex", '"archy"', '"archy@latest"'),
        ("opencode", '"enabled": true', '"enabled": true, "timeout": 20000'),
        ("continue", "schema: v1", "schema: v1  # mine"),
    ],
    ids=["cursor pinned", "cursor env", "codex pinned", "opencode timeout", "continue comment"],
)
def test_an_entry_kept_for_another_reason_still_needs_uvx(simulate_os, monkeypatch, kept):
    """Kept is not the same as fixed: a pinned version still starts with `uvx`."""
    simulate_os("linux")
    _without_uvx(monkeypatch)
    agent, old, new = kept
    _edit(_entry_file(_target(agent)), old, new)

    again = _target(agent)

    assert "left it as it is" in again.stdout
    assert again.stderr == WARNING


def test_force_puts_uvx_back_and_the_warning_with_it(simulate_os, monkeypatch):
    home = simulate_os("linux").home
    _without_uvx(monkeypatch)
    _install()
    _use_my_own_archy(home)

    forced = _install("--force")

    assert forced.stderr == WARNING


@pytest.mark.parametrize("fixed", ["cursor", "codex"])
def test_one_client_still_on_uvx_is_enough_to_warn(simulate_os, monkeypatch, fixed):
    """Whichever of the two comes first in the run."""
    simulate_os("linux")
    _without_uvx(monkeypatch)
    _edit(_entry_file(_target(fixed)), "uvx", "/opt/tools/not-uvx")

    both = _target("cursor,codex")

    assert "left it as it is" in both.stdout
    assert both.stderr == WARNING


def test_claude_with_the_plugin_has_no_entry_to_warn_about(simulate_os, monkeypatch):
    """The plugin registers the server itself and tries `archy` before `uvx`."""
    home = simulate_os("linux").home
    manifest = home / ".claude" / "plugins" / "archy" / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": "archy"}))
    _without_uvx(monkeypatch)

    result = _target("claude")

    assert not (home / ".claude.json").exists()  # the fixture took the plugin branch
    assert result.stdout.startswith("Wrote 2 file(s):\n")
    assert result.stderr == ""


@pytest.mark.parametrize(
    "text, suffix, command",
    [
        ('{"mcpServers": {"archy": {"command": "uvx", "args": ["archy", "mcp"]}}}', ".json", "uvx"),
        ('{"mcp": {"archy": {"command": ["/bin/a", "mcp"]}}}', ".json", "/bin/a"),
        ('[mcp_servers.archy]\ncommand = "a"\n', ".toml", "a"),
        ("mcpServers:\n- name: other\n  command: x\n- name: archy\n  command: b\n", ".yaml", "b"),
        ("mcpServers:\n- name: renamed\n  command: c\n", ".yaml", "c"),
        (
            '{"mcp": {"archy": {"command": ["n"]}}, "mcpServers": {"x": {"command": "y"}}}',
            ".json",
            "n",
        ),
        ('{"mcpServers": {"other": {"command": "uvx"}}}', ".json", None),
        ("mcpServers: [unclosed", ".yaml", None),
        ('{"mcp": {"archy": {"command": []}}}', ".json", None),
        ('{"mcpServers": {"archy": "uvx"}}', ".json", None),
        ("[1, 2]", ".json", None),
        ("{ not json", ".json", None),
        ("a = [", ".toml", None),
        (None, ".json", None),
    ],
)
def test_the_command_an_entry_runs_is_read_from_each_format(text, suffix, command):
    assert mcp_entry_command(text, suffix) == command


def test_a_continue_file_that_is_not_yaml_is_kept_without_a_traceback(simulate_os, monkeypatch):
    simulate_os("linux")
    _without_uvx(monkeypatch)
    _edit(_entry_file(_target("continue")), "mcpServers:", "mcpServers: [unclosed")

    again = _target("continue")

    assert again.exception is None or isinstance(again.exception, SystemExit), again.exception
    assert "left it as it is" in again.stdout
    assert again.stderr == ""
