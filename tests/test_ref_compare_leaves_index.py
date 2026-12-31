"""Comparing with a ref leaves `.git/index` as it was (#1803).

`git diff <ref>` refreshes the index's record of file times and writes the index
back when a file was touched. Each test touches a tracked file without changing
it, edits another, and asserts both the index's bytes and the changed-file list.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from archy.gitlog import changed_files_since, changed_python_since


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "protocol.file.allow=always", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def _repo(root: Path, *config: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    for setting in ("user.email=a@b.c", "user.name=n", "commit.gpgsign=false", *config):
        _git(root, "config", *setting.split("=", 1))
    (root / "same.py").write_text("x = 1\n")
    (root / "edited.py").write_text("y = 1\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "one")
    return root


def _touch_and_edit(root: Path) -> None:
    """`same.py` gets a new time and the same bytes; `edited.py` new bytes."""
    later = time.time() + 60
    os.utime(root / "same.py", (later, later))
    (root / "edited.py").write_text("y = 2\n")
    (root / "new.py").write_text("z = 1\n")


def _index(repo: Path) -> Path:
    return repo / _git(repo, "rev-parse", "--git-path", "index")


def test_git_itself_rewrites_the_index_here(tmp_path: Path):
    """The fixture reaches the thing: without care, this diff changes the index."""
    repo = _repo(tmp_path / "r")
    _touch_and_edit(repo)
    before = _index(repo).read_bytes()
    _git(repo, "diff", "--name-status", "HEAD")
    assert _index(repo).read_bytes() != before


@pytest.mark.parametrize("config", [(), ("core.untrackedCache=true",)], ids=["plain", "cache"])
@pytest.mark.parametrize("changed", [changed_python_since, changed_files_since])
def test_a_ref_comparison_leaves_the_index_and_lists_what_changed(
    tmp_path: Path, config: tuple[str, ...], changed
):
    repo = _repo(tmp_path / "r", *config)
    _touch_and_edit(repo)
    before = _index(repo).read_bytes()

    found = changed(repo, "HEAD")

    assert _index(repo).read_bytes() == before
    assert (sorted(found.present), found.removed) == (["edited.py", "new.py"], ())


def test_an_edit_made_in_the_second_of_the_commit_is_still_seen_a_second_later(tmp_path: Path):
    """`edited.py` keeps its size, and its time is the commit's to the second. git
    reads its bytes only because the index is no newer than that time. A copy of
    the index stamped with the time of the copy would be newer, and the edit
    would go unseen: 7 runs of 30 showed that before the copy kept its time."""
    repo = _repo(tmp_path / "r")
    same = _index(repo).stat().st_mtime
    (repo / "edited.py").write_text("y = 2\n")
    os.utime(repo / "edited.py", (same, same))
    time.sleep(1.1)

    assert changed_python_since(repo, "HEAD").present == ("edited.py",)


def test_a_linked_worktree_s_own_index_is_left_too(tmp_path: Path):
    repo = _repo(tmp_path / "r")
    linked = tmp_path / "linked"
    _git(repo, "worktree", "add", "-q", str(linked), "-b", "other")
    _touch_and_edit(linked)
    index = Path(_git(linked, "rev-parse", "--path-format=absolute", "--git-path", "index"))
    assert index != _index(repo)
    before = index.read_bytes()

    found = changed_python_since(linked, "HEAD")

    assert index.read_bytes() == before
    assert sorted(found.present) == ["edited.py", "new.py"]


def test_a_submodule_s_index_is_left_too(tmp_path: Path):
    inner = _repo(tmp_path / "inner")
    repo = _repo(tmp_path / "r")
    _git(repo, "submodule", "add", "-q", str(inner), "sub")
    _git(repo, "commit", "-qm", "sub")
    _touch_and_edit(repo / "sub")
    index = Path(_git(repo / "sub", "rev-parse", "--path-format=absolute", "--git-path", "index"))
    before = (index.read_bytes(), _index(repo).read_bytes())

    found = changed_python_since(repo, "HEAD")

    assert (index.read_bytes(), _index(repo).read_bytes()) == before
    assert sorted(found.present) == ["sub/edited.py", "sub/new.py"]


def test_a_repository_with_no_index_is_not_given_one(tmp_path: Path):
    repo = _repo(tmp_path / "r")
    _index(repo).unlink()

    changed_python_since(repo, "HEAD")

    assert not _index(repo).exists()


def test_no_copy_of_the_index_is_left_behind(tmp_path: Path, monkeypatch):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(scratch))
    repo = _repo(tmp_path / "r")
    _touch_and_edit(repo)

    changed_python_since(repo, "HEAD")

    assert list(scratch.iterdir()) == []
