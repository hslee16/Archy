"""Churn counts a file in a nested repository from that repository's log (#1953)."""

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


def test_a_submodule_added_after_the_ref_is_counted_whole(tmp_path: Path):
    root = _super(tmp_path)

    assert _churn(root, "HEAD~1")["vendor/pkg/big.py"] == 3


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
