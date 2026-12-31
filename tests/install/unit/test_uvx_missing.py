"""Install says so when the command it wrote cannot run on this machine (#1883).

Every adapter writes `uvx archy mcp`. With archy from `pip` or `pipx` and no uv,
install used to report success and every client then failed to start the server.
"""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.install import base

WARNING = (
    "Warning: `uvx` is not on PATH, so the entry written (`uvx archy mcp`) cannot start "
    "the server. Install uv (https://docs.astral.sh/uv/), or change the entry's command "
    "to an `archy` you have installed; a re-run keeps an entry you changed.\n"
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
    assert removed.stderr == ""
