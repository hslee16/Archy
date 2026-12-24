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
    counts = git_churn(repo)
    assert counts is not None
    pkg = repo.resolve() / "pkg"
    assert counts[str(pkg / "real.py")] == 2
    assert counts[str(pkg / "alias.py")] == 1


def test_functions_of_a_link_are_blamed_on_the_target(repo: Path) -> None:
    [row] = compute_function_hotspots(repo, "pkg/alias.py")
    assert row.commits == 2
