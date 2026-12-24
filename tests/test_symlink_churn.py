"""A commit to a tracked symlink is not a commit to the file it points at (#1631)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from archy.gitlog import git_churn
from archy.hotspots import compute_function_hotspots


def _commit(repo: Path, message: str) -> None:
    run = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*run, "add", "."], check=True, capture_output=True)
    subprocess.run([*run, "commit", "-qm", message], check=True, capture_output=True)


def _churn(repo: Path) -> dict[str, int]:
    counts = git_churn(repo)
    assert counts is not None
    return {Path(p).relative_to(repo.resolve()).as_posix(): n for p, n in counts.items()}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """`real.py` in two commits, `alias.py` (a link to it) in the first only."""
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "real.py").write_text("def f(x):\n    if x:\n        return 1\n    return 2\n")
    (pkg / "alias.py").symlink_to("real.py")
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    _commit(tmp_path, "one")
    (pkg / "real.py").write_text("def f(x):\n    if x:\n        return 1\n    return 3\n")
    _commit(tmp_path, "two")
    return tmp_path


def test_the_links_commit_is_not_the_targets(repo: Path) -> None:
    assert _churn(repo) == {"pkg/__init__.py": 1, "pkg/real.py": 2}


def test_functions_of_a_link_are_blamed_on_the_target(repo: Path) -> None:
    [row] = compute_function_hotspots(repo, "pkg/alias.py")
    assert row.commits == 2


def test_a_retarget_of_the_link_adds_nothing(repo: Path) -> None:
    (repo / "pkg" / "alias.py").unlink()
    (repo / "pkg" / "alias.py").symlink_to("__init__.py")
    _commit(repo, "retarget")
    assert _churn(repo) == {"pkg/__init__.py": 1, "pkg/real.py": 2}


def test_a_file_moved_behind_a_link_keeps_its_history(repo: Path) -> None:
    pkg = repo / "pkg"
    (pkg / "real.py").rename(pkg / "new.py")
    (pkg / "real.py").symlink_to("new.py")
    _commit(repo, "move")
    (pkg / "alias.py").unlink()
    assert _churn(repo)["pkg/new.py"] == 3


def test_a_renamed_link_adds_nothing(repo: Path) -> None:
    (repo / "pkg" / "alias.py").rename(repo / "pkg" / "other.py")
    _commit(repo, "rename the link")
    assert _churn(repo)["pkg/real.py"] == 2


@pytest.mark.parametrize("target", ["outside.py", "impl"])
def test_a_link_that_alone_holds_its_module_keeps_its_history(tmp_path: Path, target: str) -> None:
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    held = tmp_path / target if target == "outside.py" else repo / "pkg" / target
    held.write_text("x = 1\n")
    (repo / "pkg" / "mod.py").symlink_to(held)
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    _commit(repo, "one")
    counts = git_churn(repo)
    assert counts is not None
    assert sum(counts.values()) == 1
