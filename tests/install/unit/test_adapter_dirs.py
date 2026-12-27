"""The directory helpers the adapters share (#707): a client's config home per scope, and
its per-user install directories on Windows. Every expected path is written out by hand."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.install.adapters.claude import ClaudeAdapter
from archy.install.adapters.codex import CodexAdapter
from archy.install.adapters.continue_ import ContinueAdapter
from archy.install.adapters.cursor import CursorAdapter
from archy.install.adapters.gemini import GeminiAdapter
from archy.install.base import Scope, scoped_dot_dir, windows_dirs

WINDOWS_DIRS = [
    (ClaudeAdapter(), [("AnthropicClaude",), ("Programs", "Claude")]),
    (CodexAdapter(), [("Programs", "codex")]),
    (ContinueAdapter(), [("Programs", "Microsoft VS Code")]),
    (CursorAdapter(), [("Programs", "cursor", "Cursor.exe")]),
]


@pytest.mark.parametrize(("adapter", "relative"), WINDOWS_DIRS, ids=lambda x: type(x).__name__)
def test_windows_install_dirs_sit_under_local_appdata(simulate_os, adapter, relative):
    fake = simulate_os("win32")

    assert adapter.windows_install_dirs() == [fake.local_appdata.joinpath(*r) for r in relative]


@pytest.mark.parametrize(("adapter", "_"), WINDOWS_DIRS, ids=lambda x: type(x).__name__)
def test_there_are_no_windows_install_dirs_where_local_appdata_is_unset(simulate_os, adapter, _):
    fake = simulate_os("linux")
    assert fake.local_appdata is None  # the fixture reaches the unset case

    assert adapter.windows_install_dirs() == []


def test_windows_dirs_keeps_every_path_in_the_order_given(simulate_os):
    fake = simulate_os("win32")

    assert windows_dirs(("a",), ("b", "c")) == [
        fake.local_appdata / "a",
        fake.local_appdata / "b" / "c",
    ]


@pytest.mark.parametrize(
    ("adapter", "config_file"),
    [
        (ContinueAdapter(), Path(".continue") / "mcpServers" / "archy.yaml"),
        (CursorAdapter(), Path(".cursor") / "mcp.json"),
        (GeminiAdapter(), Path(".gemini") / "settings.json"),
    ],
    ids=lambda x: type(x).__name__,
)
def test_config_lives_under_the_dot_dir_of_each_scope(simulate_os, tmp_path, adapter, config_file):
    fake = simulate_os("linux")
    proj = tmp_path / "proj"

    assert adapter.config_paths(Scope.GLOBAL) == [fake.home / config_file]
    assert adapter.config_paths(Scope.LOCAL, project_root=proj) == [proj / config_file]


def test_a_local_dot_dir_with_no_project_root_is_under_the_working_directory(
    simulate_os, tmp_path, monkeypatch
):
    simulate_os("linux")
    monkeypatch.chdir(tmp_path)

    assert scoped_dot_dir(Scope.LOCAL, None, ".x") == tmp_path / ".x"
