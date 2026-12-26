"""Client configuration overrides move the files the clients read (#797, #1882)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.install import paths
from archy.install.adapters.claude import ClaudeAdapter
from archy.install.adapters.codex import CodexAdapter
from archy.install.adapters.copilot import CopilotAdapter
from archy.install.adapters.gemini import GeminiAdapter
from archy.install.adapters.opencode import OpencodeAdapter
from archy.install.base import Scope


def _files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


@pytest.fixture
def relocated(simulate_os, monkeypatch, tmp_path):
    fake = simulate_os("linux")
    codex_home = tmp_path / "codexhome"
    xdg = tmp_path / "xdg"
    assert codex_home != fake.home / ".codex"
    assert xdg != fake.home / ".config"
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    return fake, codex_home, xdg


def test_install_and_uninstall_use_the_variables_dirs(relocated):
    fake, codex_home, xdg = relocated

    result = CliRunner().invoke(main, ["install", "--target", "codex,opencode", "-y"])

    assert result.exit_code == 0, result.output
    assert _files(fake.home) == []
    # No AGENTS.md: a global install writes no instruction block (#560).
    assert _files(codex_home) == [codex_home / "config.toml"]
    assert _files(xdg) == [xdg / "opencode" / "opencode.json"]

    result = CliRunner().invoke(main, ["uninstall", "--target", "codex,opencode", "-y"])

    assert result.exit_code == 0, result.output
    assert "archy" not in (codex_home / "config.toml").read_text(encoding="utf-8")
    assert "archy" not in (xdg / "opencode" / "opencode.json").read_text(encoding="utf-8")


def test_print_config_names_the_variables_dirs(relocated):
    _, codex_home, xdg = relocated

    assert str(codex_home / "config.toml") in (
        CliRunner().invoke(main, ["install", "--print-config", "codex"]).output
    )
    assert str(xdg / "opencode" / "opencode.json") in (
        CliRunner().invoke(main, ["install", "--print-config", "opencode"]).output
    )


def test_detection_looks_in_the_variables_dirs(relocated):
    fake, codex_home, xdg = relocated

    assert CodexAdapter().detection_paths() == [codex_home]
    assert OpencodeAdapter().detection_paths() == [xdg / "opencode"]
    assert fake.home / ".codex" not in CodexAdapter().detection_paths()


def test_defaults_stay_when_the_variables_are_unset(simulate_os):
    fake = simulate_os("linux")

    assert paths.codex_home() == fake.home / ".codex"
    assert paths.xdg_config_home() == fake.home / ".config"


def test_a_relative_xdg_config_home_is_ignored(simulate_os, monkeypatch):
    fake = simulate_os("linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative/config")

    assert paths.xdg_config_home() == fake.home / ".config"


def test_windows_keeps_appdata_for_opencode(simulate_os, monkeypatch, tmp_path):
    fake = simulate_os("win32")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    assert OpencodeAdapter().detection_paths() == [fake.appdata / "opencode"]


def test_simulate_os_clears_the_variables_a_runner_may_set(simulate_os, monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "from-the-runner"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "from-the-runner"))
    fake = simulate_os("linux")

    assert CodexAdapter().detection_paths() == [fake.home / ".codex"]
    assert OpencodeAdapter().detection_paths() == [fake.home / ".config" / "opencode"]


@pytest.mark.parametrize("platform", ["linux", "darwin", "win32"])
def test_client_roots_apply_to_the_whole_install_cycle(
    simulate_os, monkeypatch, tmp_path, platform
):
    fake = simulate_os(platform)
    claude = tmp_path / "claude-profile"
    copilot = tmp_path / "copilot-profile"
    gemini = tmp_path / "gemini-profile"
    assert claude != fake.home / ".claude"
    assert copilot != fake.home / ".copilot"
    assert gemini != fake.home
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    monkeypatch.setenv("COPILOT_HOME", str(copilot))
    monkeypatch.setenv("GEMINI_CLI_HOME", str(gemini))

    runner = CliRunner()
    targets = ["--target", "claude,copilot,gemini", "-y"]
    installed = runner.invoke(main, ["install", *targets])
    assert installed.exit_code == 0, installed.output
    assert _files(fake.home) == []
    assert set(_files(claude)) == {
        claude / ".claude.json",
        claude / "settings.json",
        claude / "archy-permissions.json",
    }
    files = {
        "claude": claude / ".claude.json",
        "copilot": copilot / "mcp-config.json",
        "gemini": gemini / ".gemini" / "settings.json",
    }
    for name, path in files.items():
        assert "archy" in path.read_text(encoding="utf-8")
        printed = runner.invoke(main, ["install", "--print-config", name])
        assert printed.exit_code == 0, printed.output
        assert str(path) in printed.output
    assert ClaudeAdapter().detection_paths() == [files["claude"], claude]
    assert CopilotAdapter().detection_paths() == [copilot]
    assert GeminiAdapter().detection_paths() == [gemini / ".gemini"]

    project = tmp_path / "project"
    assert ClaudeAdapter().config_paths(Scope.LOCAL, project) == [project / ".mcp.json"]
    assert CopilotAdapter().config_paths(Scope.LOCAL, project) == [project / ".github" / "mcp.json"]
    assert GeminiAdapter().config_paths(Scope.LOCAL, project) == [
        project / ".gemini" / "settings.json"
    ]

    removed = runner.invoke(main, ["uninstall", *targets])
    assert removed.exit_code == 0, removed.output
    for path in files.values():
        assert "archy" not in path.read_text(encoding="utf-8")
    assert _files(fake.home) == []
