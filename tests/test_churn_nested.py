"""Churn counts a file in a nested repository from that repository's log (#1953)."""

import os
from pathlib import Path

import pytest

from archy.gitlog import git_churn
from tests.git_helpers import git, init_git_repo


def _commit(repo: Path, name: str, times: int) -> None:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    for n in range(times):
        (repo / name).write_text(f"x = {n} + {times}\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", f"{name} {n}")


def _library(tmp_path: Path) -> Path:
    lib = tmp_path / "lib"
    lib.mkdir()
    init_git_repo(lib)
    _commit(lib, "pkg/big.py", 3)
    return lib


def _super(tmp_path: Path) -> Path:
    root = tmp_path / "super"
    root.mkdir()
    init_git_repo(root)
    _commit(root, "app/main.py", 2)
    lib = _library(tmp_path)
    git(root, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "vendor")
    git(root, "commit", "-qm", "sub")
    return root


def _churn(root: Path, since: str | None = None) -> dict[str, int]:
    counts = git_churn(root, since=since)
    assert counts is not None
    return {Path(p).relative_to(root.resolve()).as_posix(): n for p, n in counts.items()}


def test_a_submodule_file_has_its_own_history(tmp_path: Path):
    assert _churn(_super(tmp_path)) == {"app/main.py": 2, "vendor/pkg/big.py": 3}


def test_a_scan_below_the_root_leaves_the_submodule_out(tmp_path: Path):
    root = _super(tmp_path)

    counts = git_churn(root / "app")

    assert counts is not None
    assert [Path(p).name for p in counts] == ["main.py"]


def test_a_ref_reads_the_submodule_from_the_commit_recorded_then(tmp_path: Path):
    root = _super(tmp_path)
    git(root, "tag", "before")
    _commit(root / "vendor", "pkg/big.py", 2)

    assert _churn(root, "before") == {"vendor/pkg/big.py": 2}


def test_a_submodule_added_after_the_ref_is_read_from_its_date(tmp_path: Path):
    root = _super(tmp_path)

    assert _churn(root, "HEAD~1")["vendor/pkg/big.py"] == 3


def _clone_with_old_history(root: Path) -> Path:
    nested = root / "tools"
    nested.mkdir()
    init_git_repo(nested)
    (nested / "run.py").write_text("x = 1\n")
    git(nested, "add", "-A")
    old = "2001-01-01T00:00:00Z"
    git(nested, "commit", "-qm", "old", env=os.environ | {"GIT_COMMITTER_DATE": old})
    return nested


def test_a_clone_older_than_the_ref_has_no_commits_in_the_window(tmp_path: Path):
    root = _super(tmp_path)
    _clone_with_old_history(root)

    assert _churn(root)["tools/run.py"] == 1
    assert "tools/run.py" not in _churn(root, "HEAD")


def test_a_broken_git_directory_is_not_followed(tmp_path: Path):
    root = _super(tmp_path)
    (root / "vendor" / ".git").unlink()
    (root / "vendor" / ".git").mkdir()

    assert _churn(root) == {"app/main.py": 2}


def test_a_linked_worktree_is_not_counted_again(tmp_path: Path):
    root = _super(tmp_path)
    git(root, "worktree", "add", "-q", "wt", "-b", "other")

    assert _churn(root) == {"app/main.py": 2, "vendor/pkg/big.py": 3}


def test_a_directory_that_became_a_submodule_keeps_its_history(tmp_path: Path):
    root = tmp_path / "super"
    root.mkdir()
    init_git_repo(root)
    _commit(root, "vendor/pkg/big.py", 2)
    git(root, "rm", "-rq", "vendor")
    git(root, "commit", "-qm", "drop")
    lib = _library(tmp_path)
    git(root, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "vendor")

    # Three commits in the library, and three the parent made: two writes and the drop.
    assert _churn(root)["vendor/pkg/big.py"] == 6


@pytest.mark.parametrize("since", [None, "2000-01-01"])
def test_an_untracked_nested_repository_is_counted(tmp_path: Path, since: str | None):
    root = tmp_path / "super"
    root.mkdir()
    init_git_repo(root)
    _commit(root, "app/main.py", 1)
    nested = root / "tools"
    nested.mkdir()
    init_git_repo(nested)
    _commit(nested, "run.py", 4)

    assert _churn(root, since) == {"app/main.py": 1, "tools/run.py": 4}


def test_a_staged_submodule_is_counted(tmp_path: Path):
    root = tmp_path / "super"
    root.mkdir()
    init_git_repo(root)
    _commit(root, "app/main.py", 1)
    lib = _library(tmp_path)
    git(root, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "vendor")

    assert _churn(root)["vendor/pkg/big.py"] == 3
