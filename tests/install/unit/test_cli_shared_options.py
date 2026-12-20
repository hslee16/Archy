"""install and uninstall share five option declarations and keep their own help (#826)."""

from __future__ import annotations

from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.cli_install import _scope_of
from archy.install import Scope

SHARED = ("target", "location", "project_root", "yes", "no_permissions")


@pytest.mark.parametrize(
    ("command", "expected_help"),
    [
        (
            "install",
            [
                "Which agents to configure: auto-detected, all, or a comma list of ids.",
                "Configure for every project (global) or just this one (local).",
                "Project root for --location=local writes (defaults to the cwd).",
                "Skip the confirmation prompt.",
                "Do not seed Claude's permission allowlist for the archy tools.",
            ],
        ),
        (
            "uninstall",
            [
                "Which agents to clean up: auto-detected, all, or a comma list of ids.",
                "Remove from every project (global) or just this one (local).",
                "Project root for --location=local removals (defaults to the cwd).",
                "Skip the confirmation prompt.",
                "Leave Claude's permission allowlist untouched.",
            ],
        ),
    ],
)
def test_shared_options_keep_order_and_command_help(command: str, expected_help: list[str]):
    options = [p for p in main.commands[command].params if isinstance(p, click.Option)]

    assert [o.opts for o in options[:5]] == [
        ["--target"],
        ["--location"],
        ["--project-root"],
        ["--yes", "-y"],
        ["--no-permissions"],
    ]
    assert [o.help for o in options[:5]] == expected_help
    result = CliRunner().invoke(main, [command, "--help"], terminal_width=80)
    assert result.exit_code == 0, result.output
    flat = " ".join(result.output.split())
    assert all(text in flat for text in expected_help)


@pytest.mark.parametrize(
    ("location", "expected"), [("local", Scope.LOCAL), ("global", Scope.GLOBAL)]
)
def test_scope_of_location(location: str, expected: Scope):
    assert _scope_of(location) is expected


@pytest.mark.parametrize("command", ["install", "uninstall"])
def test_shared_option_defaults(command: str):
    with main.commands[command].make_context(command, []) as context:
        values = [context.params[name] for name in SHARED]

    assert values == ["auto", "global", None, False, False]


@pytest.mark.parametrize("command", ["install", "uninstall"])
def test_shared_options_parse_explicit_values(command: str, tmp_path: Path):
    args = ["--target", "claude,codex", "--location", "local", "--project-root", str(tmp_path)]
    with main.commands[command].make_context(command, [*args, "-y", "--no-permissions"]) as context:
        values = [context.params[name] for name in SHARED]

    assert values == ["claude,codex", "local", tmp_path, True, True]


@pytest.mark.parametrize("command", ["install", "uninstall"])
def test_project_root_must_already_exist(command: str, tmp_path: Path):
    missing = tmp_path / "typo" / "sub"

    result = CliRunner().invoke(
        main,
        [
            command,
            "--location",
            "local",
            "--project-root",
            str(missing),
            "--target",
            "all",
            "-y",
        ],
    )

    assert result.exit_code == 2, result.output
    assert "does not exist" in result.output
    assert not missing.exists()


def test_project_root_must_be_a_directory(tmp_path: Path):
    not_a_directory = tmp_path / "project.txt"
    not_a_directory.write_text("keep me\n", encoding="utf-8")

    result = CliRunner().invoke(
        main,
        [
            "install",
            "--location",
            "local",
            "--project-root",
            str(not_a_directory),
            "--target",
            "all",
            "-y",
        ],
    )

    assert result.exit_code == 2, result.output
    assert "is a file" in result.output
    assert not_a_directory.read_text(encoding="utf-8") == "keep me\n"


@pytest.mark.parametrize(("command", "done"), [("install", "Wrote"), ("uninstall", "Cleaned up")])
def test_declining_the_prompt_aborts_cleanly_without_a_summary(
    command: str, done: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    result = CliRunner().invoke(main, [command, "--target", "all"], input="n\n")
    assert result.exit_code == 0, result.output
    assert "Aborted." in result.output
    assert done not in result.output
    assert not list(tmp_path.iterdir())
