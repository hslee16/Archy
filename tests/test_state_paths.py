"""`.archy/` comes with the scanned repository, so archy does not trust what is in it."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.index import open_index
from archy.mcp import create_server
from archy.state_paths import UnsafeStatePathError
from tests.mcp_helpers import call_tool


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "proj"
    (project / "pkg").mkdir(parents=True)
    (project / "pkg" / "__init__.py").write_text("")
    (project / "pkg" / "a.py").write_text("from pkg import b\n")
    (project / "pkg" / "b.py").write_text("")
    return project


def _git(project: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=project,
        check=True,
        capture_output=True,
    )


def _linked_file(tmp_path: Path, name: str) -> tuple[Path, Path]:
    """A project whose `.archy/<name>` is a link to a file outside it."""
    project = _project(tmp_path)
    outside = tmp_path / "outside"
    outside.write_text("untouched\n")
    (project / ".archy").mkdir()
    (project / ".archy" / name).symlink_to(outside)
    return project, outside


def _linked_dir(tmp_path: Path) -> tuple[Path, Path]:
    """A project whose whole `.archy` is a link to a directory outside it."""
    project = _project(tmp_path)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (project / ".archy").symlink_to(outside, target_is_directory=True)
    return project, outside


_WRITERS = [
    ("baseline.json", ["snapshot"]),
    ("history.jsonl", ["score", "--record"]),
    ("index.db", ["index", "sync"]),
]


@pytest.mark.parametrize(("name", "command"), _WRITERS)
def test_cli_refuses_a_linked_state_file(tmp_path: Path, name: str, command: list[str]) -> None:
    project, outside = _linked_file(tmp_path, name)

    result = CliRunner().invoke(main, [*command, str(project)])

    assert result.exit_code == 2, result.output
    assert f"{name} is a symlink to {outside.resolve()}" in result.stderr
    assert result.stdout == ""
    assert outside.read_text() == "untouched\n"


@pytest.mark.parametrize(("name", "command"), _WRITERS)
def test_cli_refuses_a_linked_state_dir(tmp_path: Path, name: str, command: list[str]) -> None:
    project, outside = _linked_dir(tmp_path)

    result = CliRunner().invoke(main, [*command, str(project)])

    assert result.exit_code == 2, result.output
    assert f".archy is a link to {outside.resolve()}" in result.stderr
    assert list(outside.iterdir()) == []


def test_cli_index_clear_does_not_delete_through_a_linked_dir(tmp_path: Path) -> None:
    project, outside = _linked_dir(tmp_path)
    (outside / "index.db").write_text("someone else's\n")

    result = CliRunner().invoke(main, ["index", "clear", str(project)])

    assert result.exit_code == 2, result.output
    assert (outside / "index.db").exists()


def test_cli_index_clear_removes_a_linked_cache_but_not_its_target(tmp_path: Path) -> None:
    project, outside = _linked_file(tmp_path, "index.db")

    result = CliRunner().invoke(main, ["index", "clear", str(project)])

    assert result.exit_code == 0, result.output
    assert not (project / ".archy" / "index.db").is_symlink()
    assert outside.exists()


@pytest.mark.parametrize(
    ("name", "tool", "arguments"),
    [
        ("baseline.json", "archy_snapshot", {}),
        ("history.jsonl", "archy_score", {"record": True}),
        ("index.db", "archy_check", {}),
    ],
)
def test_mcp_refuses_a_linked_state_file_and_says_why(
    tmp_path: Path, name: str, tool: str, arguments: dict
) -> None:
    project, outside = _linked_file(tmp_path, name)
    (project / "archy.yaml").write_text("layers: {pkg: {modules: ['pkg.**']}}\n")

    with pytest.raises(Exception, match=rf"{name} is a symlink to .*so archy will not use it"):
        call_tool(create_server(), tool, {"path": str(project), **arguments})

    assert outside.read_text() == "untouched\n"


@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm"])
def test_cache_sidecar_link_is_refused(tmp_path: Path, suffix: str) -> None:
    project, _outside = _linked_file(tmp_path, f"index.db{suffix}")

    with pytest.raises(UnsafeStatePathError, match="is a symlink"):
        open_index(project / ".archy" / "index.db")


@pytest.mark.parametrize("name", ["index.db", "Index.DB"])
def test_a_cache_tracked_by_git_is_refused(tmp_path: Path, name: str) -> None:
    project = _project(tmp_path)
    open_index(project / ".archy" / "index.db").close()
    (project / ".archy" / "index.db").rename(project / ".archy" / name)
    _git(project, "init", "-q")
    _git(project, "add", "-f", ".")
    (project / ".archy" / name).rename(project / ".archy" / "index.db")

    with pytest.raises(UnsafeStatePathError, match="is tracked by git"):
        open_index(project / ".archy" / "index.db")


def test_an_untracked_cache_in_a_repository_is_used(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _git(project, "init", "-q")
    _git(project, "add", ".")

    open_index(project / ".archy" / "index.db").close()
    open_index(project / ".archy" / "index.db").close()


def test_committed_baseline_and_history_are_still_written(tmp_path: Path) -> None:
    """Committing the history is documented (docs/CI.md), so only the cache minds tracking."""
    project = _project(tmp_path)
    runner = CliRunner()
    assert runner.invoke(main, ["snapshot", str(project)]).exit_code == 0
    assert runner.invoke(main, ["score", "--record", str(project)]).exit_code == 0
    _git(project, "init", "-q")
    _git(project, "add", "-f", ".")
    _git(project, "commit", "-qm", "state")

    snapshot = runner.invoke(main, ["snapshot", str(project)])
    score = runner.invoke(main, ["score", "--record", str(project)])

    assert (snapshot.exit_code, score.exit_code) == (0, 0), snapshot.output + score.output
    assert len((project / ".archy" / "history.jsonl").read_text().splitlines()) == 2
