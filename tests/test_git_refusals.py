"""When git itself refuses, the reason shown is git's and not a guess (#1629)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import hotspots
from archy.cli import main
from archy.gitlog import git_failure
from archy.mcp_runs_git import run_what_to_refactor_next

DUBIOUS = "detected dubious ownership"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "a.py").write_text("def f():\n    return 1\n")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "one")
    return tmp_path


@pytest.mark.parametrize(
    "args",
    [
        ["hotspots"],
        ["hotspots", "--functions", "pkg/a.py"],
        ["coupling"],
        ["diff", "--since", "HEAD"],
        ["health", "--churn"],
        ["what-to-refactor-next"],
    ],
)
def test_a_repository_git_will_not_open_is_not_called_missing(
    repo: Path, monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    command, *rest = args
    result = CliRunner().invoke(main, [command, str(repo), *rest])
    said = result.output + result.stderr
    assert DUBIOUS in said
    assert "not inside a git repository" not in said


def test_score_record_warns_that_it_has_no_commit(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    result = CliRunner().invoke(main, ["score", str(repo), "--record"])
    assert result.exit_code == 0
    assert DUBIOUS in result.stderr


def test_blame_quotes_git(repo: Path) -> None:
    _git(repo, "config", "blame.ignoreRevsFile", ".git-blame-ignore-revs")
    with pytest.raises(ValueError, match="git said: fatal: could not open object name list"):
        hotspots._blame_commits(repo, "pkg/a.py")


def test_blame_of_an_untracked_file_keeps_archys_wording(repo: Path) -> None:
    (repo / "pkg" / "new.py").write_text("x = 1\n")
    with pytest.raises(ValueError, match="not tracked by git"):
        hotspots._blame_commits(repo, "pkg/new.py")


def test_outside_any_repository_there_is_no_git_reason(tmp_path: Path) -> None:
    assert git_failure(tmp_path, "rev-parse", "--show-toplevel") is None
    result = CliRunner().invoke(main, ["hotspots", str(tmp_path)])
    assert "is not inside a git repository" in result.stderr


def test_a_history_git_cannot_read_is_reported_past_a_readable_toplevel(repo: Path) -> None:
    head = (repo / ".git" / "HEAD").read_text().split(": ", 1)[1].strip()
    sha = (repo / ".git" / head).read_text().strip()
    (repo / ".git" / "objects" / sha[:2] / sha[2:]).unlink()
    result = CliRunner().invoke(main, ["hotspots", str(repo)])
    assert "git could not read the history" in result.stderr


def test_the_mcp_ranking_note_quotes_git(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    note = run_what_to_refactor_next(repo, top_n=5, min_risk=0.15, since=None).model_dump()["note"]
    assert DUBIOUS in note
