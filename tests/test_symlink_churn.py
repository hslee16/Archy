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


def _git(repo: Path, *args: str) -> None:
    run = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*run, *args], check=True, capture_output=True)


def _move_behind_link(repo: Path) -> None:
    (repo / "pkg" / "real.py").rename(repo / "pkg" / "new.py")
    (repo / "pkg" / "real.py").symlink_to("new.py")


def test_a_staged_move_behind_a_link_loses_no_history(repo: Path) -> None:
    _move_behind_link(repo)
    _git(repo, "add", "-A")
    assert _churn(repo)["pkg/new.py"] == 2


def test_edits_on_a_parallel_branch_still_count(repo: Path) -> None:
    _git(repo, "checkout", "-qb", "side")
    _move_behind_link(repo)
    _commit(repo, "move")
    _git(repo, "checkout", "-q", "-")
    for n in (4, 5):
        (repo / "pkg" / "real.py").write_text(f"def f(x):\n    return {n}\n")
        _git(repo, "commit", "-qam", str(n), "--date", f"2040-01-0{n}T00:00:00")
    # Keep the side branch's tree, the link; git cannot merge a file with a link itself.
    _git(repo, "checkout", "-q", "side")
    _git(repo, "merge", "-q", "--no-edit", "-s", "ours", "-")
    # one, two, the move, 4 and 5
    assert _churn(repo)["pkg/new.py"] == 5


def test_a_link_removed_and_added_again_adds_nothing(repo: Path) -> None:
    alias = repo / "pkg" / "alias.py"
    alias.unlink()
    _commit(repo, "remove")
    alias.symlink_to("real.py")
    _commit(repo, "again")
    assert _churn(repo)["pkg/real.py"] == 2


def test_a_decomposed_target_name_is_still_recognised(tmp_path: Path) -> None:
    name = "cafe\u0301.py"
    (tmp_path / name).write_text("x = 1\n")
    (tmp_path / "alias.py").symlink_to(name)
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    _commit(tmp_path, "one")
    assert sum(_churn(tmp_path).values()) == 1


def test_an_untracked_link_is_still_refused(repo: Path) -> None:
    (repo / "pkg" / "loose.py").symlink_to("real.py")
    with pytest.raises(ValueError, match="not tracked by git"):
        compute_function_hotspots(repo, "pkg/loose.py")


@pytest.mark.parametrize("spelling", ["./pkg/alias.py", "pkg/../pkg/alias.py", "absolute"])
def test_a_link_is_blamed_on_its_target_however_it_is_spelled(repo: Path, spelling: str) -> None:
    file = str(repo / "pkg" / "alias.py") if spelling == "absolute" else spelling
    [row] = compute_function_hotspots(repo, file)
    assert row.commits == 2
