"""A whole-history `git log` is read again only when the history moves (#1995)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from archy import git_history, gitlog
from archy.coupling import git_cochange
from archy.gitlog import git_churn


def _git(root: Path, *args: str) -> str:
    identity = ("-c", "user.email=a@b.c", "-c", "user.name=a", "-c", "commit.gpgsign=false")
    done = subprocess.run(
        ["git", "-C", str(root), *identity, *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def _commit(root: Path, name: str, text: str) -> str:
    (root / name).write_text(text)
    _git(root, "add", name)
    _git(root, "commit", "-qm", text or name)
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Two commits to `a.py`."""
    git_history._kept_log.cache_clear()
    _git(tmp_path, "init", "-q")
    _commit(tmp_path, "a.py", "x = 1\n")
    _commit(tmp_path, "a.py", "x = 2\n")
    return tmp_path


@pytest.fixture
def logs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """The arguments of every `git log` that `gitlog` ran."""
    seen: list[tuple[str, ...]] = []
    real = git_history.run_git_text

    def spy(root, *args, **kwargs):
        if args[0] == "log":
            seen.append(args)
        return real(root, *args, **kwargs)

    monkeypatch.setattr(git_history, "run_git_text", spy)
    monkeypatch.setattr(gitlog, "run_git_text", spy)
    return seen


def _count(root: Path, name: str = "a.py") -> int:
    churn = git_churn(root)
    assert churn is not None
    return churn.get(str(root.resolve() / name), 0)


def test_an_unchanged_history_is_logged_once(repo: Path, logs: list):
    assert _count(repo) == 2
    assert _count(repo) == 2
    cochange = git_cochange(repo)

    assert cochange is not None
    assert len(logs) == 1  # co-change asks the same question and shares the answer


def test_a_commit_is_seen(repo: Path, logs: list):
    assert _count(repo) == 2
    _commit(repo, "a.py", "x = 3\n")

    assert _count(repo) == 3
    assert len(logs) == 2


def test_a_moved_head_is_followed_both_ways(repo: Path):
    assert _count(repo) == 2
    _git(repo, "checkout", "-q", "HEAD~1")
    assert _count(repo) == 1
    _git(repo, "checkout", "-q", "-")
    assert _count(repo) == 2


def test_a_replaced_commit_is_seen(repo: Path):
    assert _count(repo) == 2
    head = _git(repo, "rev-parse", "HEAD")

    _git(repo, "replace", "--graft", head)  # HEAD now has no parent

    assert _git(repo, "rev-parse", "HEAD") == head
    assert _count(repo) == 1


def test_a_window_is_read_each_time(repo: Path, logs: list):
    git_churn(repo, since="1 year ago")
    git_churn(repo, since="1 year ago")

    assert len(logs) == 2


def test_the_log_is_of_the_commit_it_is_kept_under(repo: Path, monkeypatch: pytest.MonkeyPatch):
    real = git_history._history_state

    def then_commit(root: Path):
        state = real(root)
        monkeypatch.setattr(git_history, "_history_state", real)
        _commit(repo, "a.py", "x = 3\n")  # HEAD moves before the log runs
        return state

    monkeypatch.setattr(git_history, "_history_state", then_commit)

    assert _count(repo) == 2


@pytest.mark.parametrize(
    "change",
    ["included config", ".gitattributes", ".gitmodules", ".git/info/attributes"],
)
def test_a_change_to_how_history_is_read_reads_it_again(repo: Path, logs: list, change: str):
    extra = repo / ".git" / "extra"
    extra.write_text("")
    _git(repo, "config", "include.path", "extra")
    assert _count(repo) == 2
    assert len(logs) == 1

    if change == "included config":
        extra.write_text("[diff]\n\trenameLimit = 1\n")
    else:
        (repo / change).write_text("# changed\n")

    assert _count(repo) == 2
    assert len(logs) == 2


def test_a_repository_with_no_commits_still_says_so(tmp_path: Path):
    _git(tmp_path, "init", "-q")

    with pytest.raises(gitlog.NoCommitsError):
        git_churn(tmp_path)
