"""When git itself refuses, the reason shown is git's and not a guess (#1629)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import gitlog, hotspots, refactor_lens
from archy.cli import main
from archy.gitlog import git_failure, history_failure
from archy.mcp_runs_check import run_score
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


@pytest.fixture
def dubious(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make git refuse the repository as `safe.directory` does in a mounted checkout."""
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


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
    repo: Path, dubious: None, args: list[str]
) -> None:
    command, *rest = args
    result = CliRunner().invoke(main, [command, str(repo), *rest])
    said = result.output + result.stderr
    assert DUBIOUS in said
    assert "not inside a git repository" not in said


def test_score_record_warns_that_it_has_no_commit(repo: Path, dubious: None) -> None:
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
    assert "git failed in" in result.stderr


def test_the_mcp_ranking_note_quotes_git(repo: Path, dubious: None) -> None:
    note = run_what_to_refactor_next(repo, top_n=5, min_risk=0.15, since=None).model_dump()["note"]
    assert DUBIOUS in note


def _record(path: Path):
    return run_score(path, internal_only=True, record=True, strict=False, strict_tolerance=0.0)


def _drop_object(repo: Path, rev: str) -> None:
    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", rev], check=True, capture_output=True, text=True
    ).stdout.strip()
    (repo / ".git" / "objects" / sha[:2] / sha[2:]).unlink()


def test_a_missing_older_commit_is_not_called_missing_repository(repo: Path) -> None:
    for n in (2, 3):
        (repo / "pkg" / "a.py").write_text(f"def f():\n    return {n}\n")
        _git(repo, "commit", "-qam", str(n))
    _drop_object(repo, "HEAD~2")
    result = CliRunner().invoke(main, ["hotspots", str(repo)])
    assert "git failed in" in result.stderr
    assert "not inside a git repository" not in result.stderr


def test_score_record_warns_on_a_broken_ref_on_both_surfaces(repo: Path) -> None:
    head = (repo / ".git" / "HEAD").read_text().split(": ", 1)[1].strip()
    (repo / ".git" / head).write_text("garbage\n")
    result = CliRunner().invoke(main, ["score", str(repo), "--record"])
    assert "recorded without a commit or branch" in result.stderr
    payload = _record(repo).model_dump()
    assert "recorded without a commit or branch" in payload["record_warning"]


def test_a_repository_with_no_commits_is_not_warned_about(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("x = 1\n")
    _git(tmp_path, "init", "-q")
    assert _record(tmp_path).model_dump()["record_warning"] is None
    assert history_failure(tmp_path) is None


def test_blame_on_an_unborn_head_keeps_archys_wording(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x = 1\n")
    _git(tmp_path, "init", "-q")
    with pytest.raises(ValueError, match="has no commits yet"):
        hotspots._blame_commits(tmp_path, "a.py")


def test_a_ranking_with_rows_says_what_git_said(repo: Path, dubious: None) -> None:
    args = ["what-to-refactor-next", str(repo), "--min-risk", "0"]
    text = CliRunner().invoke(main, args).output
    assert "git could not read this repository" in text
    payload = json.loads(CliRunner().invoke(main, [*args, "--format", "json"]).output)
    assert DUBIOUS in payload["note"]
    assert "Run inside git" not in payload["note"]


def test_git_is_asked_in_english(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}
    real = subprocess.run

    def spy(*args, **kwargs):
        seen.update(kwargs["env"])
        return real(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    git_failure(repo, "status")
    assert seen["LC_ALL"] == "C"


def test_the_cli_json_carries_the_record_warning(repo: Path, dubious: None) -> None:
    result = CliRunner().invoke(main, ["score", str(repo), "--record", "--format", "json"])
    assert DUBIOUS in json.loads(result.stdout)["record_warning"]


def test_an_empty_ranking_on_a_refused_repository_points_at_git(repo: Path, dubious: None) -> None:
    note = run_what_to_refactor_next(repo, top_n=5, min_risk=1.0, since=None).model_dump()["note"]
    assert "Fix what git reports" in note


@pytest.mark.parametrize("lens", ["fused", "structural"])
def test_a_ranking_that_worked_does_not_ask_git_why(
    repo: Path, monkeypatch: pytest.MonkeyPatch, lens: str
) -> None:
    def fail(root: Path) -> None:
        raise AssertionError("nothing failed, so git has no reason to give")

    monkeypatch.setattr(refactor_lens, "history_failure", fail)
    monkeypatch.setattr(gitlog, "history_failure", fail)
    run_what_to_refactor_next(repo, lens=lens, top_n=5, min_risk=0.15, since=None)
    result = CliRunner().invoke(main, ["what-to-refactor-next", str(repo), "--lens", lens])
    assert result.exit_code == 0, result.exception
