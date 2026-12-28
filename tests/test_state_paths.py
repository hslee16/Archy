"""`.archy/` comes with the scanned repository, so archy does not trust what is in it."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import diff, dsm_io, history, state_paths
from archy.cli import main
from archy.index import open_index
from archy.mcp import create_server
from archy.state_paths import UnsafeStatePathError, read_saved
from tests.git_helpers import git
from tests.mcp_helpers import call_tool


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "proj"
    (project / "pkg").mkdir(parents=True)
    (project / "pkg" / "__init__.py").write_text("")
    (project / "pkg" / "a.py").write_text("from pkg import b\n")
    (project / "pkg" / "b.py").write_text("")
    return project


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
    git(project, "init", "-q")
    git(project, "add", "-f", ".")
    (project / ".archy" / name).rename(project / ".archy" / "index.db")

    with pytest.raises(UnsafeStatePathError, match="is tracked by git"):
        open_index(project / ".archy" / "index.db")


def test_an_untracked_cache_in_a_repository_is_used(tmp_path: Path) -> None:
    project = _project(tmp_path)
    git(project, "init", "-q")
    git(project, "add", ".")

    open_index(project / ".archy" / "index.db").close()
    open_index(project / ".archy" / "index.db").close()


def test_committed_baseline_and_history_are_still_written(tmp_path: Path) -> None:
    """Committing the history is documented (docs/CI.md), so only the cache minds tracking."""
    project = _project(tmp_path)
    runner = CliRunner()
    assert runner.invoke(main, ["snapshot", str(project)]).exit_code == 0
    assert runner.invoke(main, ["score", "--record", str(project)]).exit_code == 0
    git(project, "init", "-q")
    git(project, "add", "-f", ".")
    git(project, "commit", "-qm", "state")

    snapshot = runner.invoke(main, ["snapshot", str(project)])
    score = runner.invoke(main, ["score", "--record", str(project)])

    assert (snapshot.exit_code, score.exit_code) == (0, 0), snapshot.output + score.output
    assert len((project / ".archy" / "history.jsonl").read_text().splitlines()) == 2


@pytest.mark.parametrize("name", ["history.jsonl", "snapshot.json", "dsm.json"])
def test_a_saved_file_that_is_a_link_is_not_read(tmp_path: Path, name: str) -> None:
    state = tmp_path / ".archy"
    state.mkdir()
    (tmp_path / "other").write_text("{}\n")
    (state / name).symlink_to(tmp_path / "other")

    with pytest.raises(UnsafeStatePathError, match="symlink"):
        read_saved(state / name)


def test_a_saved_file_past_the_cap_is_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state_paths, "MAX_STATE_BYTES", 4)
    named = tmp_path / "baseline.json"
    named.write_bytes(b"12345")

    with pytest.raises(UnsafeStatePathError, match="larger than 4 bytes"):
        read_saved(named)


@pytest.mark.parametrize("read", [history.read, diff.read_snapshot, dsm_io.read_dsm])
def test_every_saved_file_reader_is_capped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read: Callable[[Path], object]
) -> None:
    monkeypatch.setattr(state_paths, "MAX_STATE_BYTES", 4)
    named = tmp_path / "saved.json"
    named.write_bytes(b'{"a": 1}')

    with pytest.raises(UnsafeStatePathError, match="larger than"):
        read(named)


def test_a_cache_git_cannot_answer_for_is_rebuilt(tmp_path: Path) -> None:
    project = _project(tmp_path)
    # A `.git` git refuses to read, as with a repository owned by another user.
    (project / ".git").write_text("not a repository\n")
    cache = project / ".archy" / "index.db"
    cache.parent.mkdir()
    cache.write_bytes(b"planted")

    state_paths.guard_cache_file(cache)

    assert not cache.exists()


def test_a_cache_outside_any_repository_is_kept(tmp_path: Path) -> None:
    cache = tmp_path / ".archy" / "index.db"
    cache.parent.mkdir()
    cache.write_bytes(b"kept")

    state_paths.guard_cache_file(cache)

    assert cache.read_bytes() == b"kept"


@pytest.mark.parametrize("name", ["index.db-journal", "index.db-wal"])
def test_a_sidecar_tracked_by_git_is_refused_without_the_cache(tmp_path: Path, name: str) -> None:
    project = _project(tmp_path)
    (project / ".archy").mkdir()
    (project / ".archy" / name).write_bytes(b"planted")
    git(project, "init", "-q")
    git(project, "add", "-f", ".")

    with pytest.raises(UnsafeStatePathError, match="is tracked by git"):
        state_paths.guard_cache_file(project / ".archy" / "index.db")


def test_an_unverifiable_cache_is_rebuilt_only_once_per_process(tmp_path: Path) -> None:
    (tmp_path / ".git").write_text("not a repository\n")
    cache = tmp_path / ".archy" / "index.db"
    cache.parent.mkdir()
    cache.write_bytes(b"planted")
    state_paths.guard_cache_file(cache)
    cache.write_bytes(b"written since")

    state_paths.guard_cache_file(cache)

    assert cache.read_bytes() == b"written since"


@pytest.mark.parametrize("read", [diff.read_snapshot, dsm_io.read_dsm])
def test_a_saved_name_holding_a_line_break_is_refused(
    tmp_path: Path, read: Callable[[Path], object]
) -> None:
    saved = tmp_path / "saved.json"
    saved.write_text(json.dumps({"cycles": [["a\n::error::forged"]]}))

    with pytest.raises(UnsafeStatePathError, match="line break"):
        read(saved)


@pytest.mark.parametrize("value", ["::error::x", "  ::add-mask::x", "a\x1b[2J", "a##[group]"])
def test_a_saved_value_that_reads_as_a_command_is_refused(value: str) -> None:
    with pytest.raises(UnsafeStatePathError):
        state_paths.reject_forging_strings(Path("saved.json"), {"nodes": [value]})


def test_a_delete_that_failed_is_tried_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".git").write_text("not a repository\n")
    cache = tmp_path / ".archy" / "index.db"
    cache.parent.mkdir()
    cache.write_bytes(b"planted")
    real = Path.unlink

    def refused(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError(self)

    monkeypatch.setattr(Path, "unlink", refused)
    with pytest.raises(PermissionError):
        state_paths.guard_cache_file(cache)
    monkeypatch.setattr(Path, "unlink", real)

    state_paths.guard_cache_file(cache)

    assert not cache.exists()


def test_trend_prints_a_forging_history_value_escaped(tmp_path: Path) -> None:
    project = _project(tmp_path)
    assert CliRunner().invoke(main, ["score", str(project), "--record"]).exit_code == 0
    recorded = project / ".archy" / "history.jsonl"
    row = json.loads(recorded.read_text())
    row["timestamp"] = "::error::x\n::error::y"
    row["commit"] = "\n::warn"
    recorded.write_text(json.dumps(row) + "\n")

    result = CliRunner().invoke(main, ["trend", str(project)])

    assert result.exit_code == 0, result.output
    assert not any(line.lstrip().startswith("::") for line in result.output.splitlines())
