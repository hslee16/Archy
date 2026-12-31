"""Comparing with a ref leaves `.git/index` as it was (#1803).

`git diff <ref>` refreshes the index's record of file times and writes the index
back when a file was touched. Each test touches a tracked file without changing
it, edits another, and asserts both the index's bytes and the changed-file list.
"""

from __future__ import annotations

import errno
import os
import subprocess
import time
from pathlib import Path

import pytest

from archy.gitcmd import scratch_index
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


def test_an_edit_the_recorded_times_do_not_show_is_still_seen(tmp_path: Path):
    """`edited.py` keeps its size and its time, so only its bytes say it changed.
    git reads them because the index is no newer than the file. A copy of the
    index stamped with the time of the copy would be newer, and the edit would
    go unseen: 7 runs of 30 showed that before the copy kept its time."""
    repo = _repo(tmp_path / "r", "core.trustctime=false")
    edited, index = repo / "edited.py", _index(repo)
    recorded = edited.stat().st_mtime_ns
    edited.write_text("y = 2\n")
    os.utime(edited, ns=(recorded, recorded))
    os.utime(index, ns=(recorded, recorded))
    assert _git(repo, "diff", "--name-only", "HEAD") == "edited.py", "git must see it unaided"
    os.utime(index, ns=(recorded, recorded))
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


SPLIT = (
    "core.splitIndex=true",
    "splitIndex.maxPercentChange=0",
    "splitIndex.sharedIndexExpire=now",
)


def test_a_split_index_keeps_its_shared_file(tmp_path: Path):
    """git looks for `sharedindex.*` in the repository, not beside the index it
    was pointed at. Refreshing a copy there wrote a new shared file and expired
    the one the real index names, after which `git status` could not start."""
    repo = _repo(tmp_path / "r", *SPLIT)
    _touch_and_edit(repo)

    def shared() -> dict[str, bytes]:
        return {f.name: f.read_bytes() for f in (repo / ".git").glob("sharedindex.*")}

    before = (_index(repo).read_bytes(), shared())
    assert before[1], "the fixture must have a split index"

    found = changed_python_since(repo, "HEAD")

    assert (_index(repo).read_bytes(), shared()) == before
    assert sorted(found.present) == ["edited.py", "new.py"]
    assert "edited.py" in _git(repo, "status", "--porcelain")


@pytest.mark.parametrize("relative", [True, False], ids=["as a hook has it", "absolute"])
def test_a_hook_s_index_is_not_taken_for_a_submodule_s(tmp_path: Path, monkeypatch, relative):
    """`git commit` exports GIT_INDEX_FILE to its hooks. Inside a submodule that
    names the wrong repository's index, or no file at all."""
    inner = _repo(tmp_path / "inner")
    repo = _repo(tmp_path / "r")
    # Only the superproject has this file: read with its index, the submodule would list it.
    (repo / "only_above.py").write_text("w = 1\n")
    _git(repo, "add", "only_above.py")
    _git(repo, "submodule", "add", "-q", str(inner), "sub")
    _git(repo, "commit", "-qm", "sub")
    _touch_and_edit(repo / "sub")
    inside = Path(_git(repo / "sub", "rev-parse", "--path-format=absolute", "--git-path", "index"))
    before = (inside.read_bytes(), _index(repo).read_bytes())
    monkeypatch.chdir(repo)
    monkeypatch.setenv("GIT_INDEX_FILE", ".git/index" if relative else str(_index(repo)))

    found = changed_python_since(repo, "HEAD")

    assert sorted(found.present) == ["sub/edited.py", "sub/new.py"]
    assert found.removed == ()
    assert (inside.read_bytes(), _index(repo).read_bytes()) == before


@pytest.mark.skipif(
    os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, reason="cannot make it unreadable"
)
def test_an_index_that_cannot_be_read_is_refused_with_the_reason(tmp_path: Path):
    repo = _repo(tmp_path / "r")
    _index(repo).chmod(0o000)
    try:
        with pytest.raises(ValueError, match="cannot copy the git index") as caught:
            changed_python_since(repo, "HEAD")
    finally:
        _index(repo).chmod(0o644)
    assert "Permission denied" in str(caught.value)


def test_a_copy_that_fails_is_a_refusal_and_not_a_run_on_the_real_index(tmp_path, monkeypatch):
    """A full temp directory, say. git on the real index would rewrite it."""
    repo = _repo(tmp_path / "r")
    _touch_and_edit(repo)
    before = _index(repo).read_bytes()

    def full(source, target):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr("archy.gitcmd.shutil.copy2", full)
    with pytest.raises(ValueError, match="No space left on device"):
        changed_python_since(repo, "HEAD")

    assert _index(repo).read_bytes() == before


def test_outside_a_repository_git_is_left_to_say_so(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("GIT_INDEX_FILE", raising=False)
    with scratch_index(tmp_path) as env:
        assert "GIT_INDEX_FILE" not in env
