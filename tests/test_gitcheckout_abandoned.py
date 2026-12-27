"""A `--since` checkout left by a killed run is removed by the next one (#1238)."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from archy.gitcheckout import checkout_at
from tests.git_helpers import git, init_git_repo

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX flock and signals")

_HOLD = """
import signal, sys, time
from pathlib import Path
from archy.gitcheckout import checkout_at

# Ignored signals are inherited (`nohup`, some runners); the test needs them to kill.
for sig in (signal.SIGTERM, signal.SIGHUP):
    signal.signal(sig, signal.SIG_DFL)

with checkout_at(Path(sys.argv[1]), "HEAD"):
    print("in", flush=True)
    time.sleep(120)
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "m.py").write_text("")
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    return root


@pytest.fixture
def tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "tmp"
    path.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(path))
    return path


@pytest.fixture
def holder(repo: Path, tmp: Path) -> Iterator[subprocess.Popen[str]]:
    """Another process, stopped inside `checkout_at`."""
    proc = subprocess.Popen(
        [sys.executable, "-c", _HOLD, str(repo)],
        env={**os.environ, "TMPDIR": str(tmp)},
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    assert proc.stdout.readline() == "in\n"
    yield proc
    proc.kill()
    proc.wait()


def _checkouts(tmp: Path) -> list[Path]:
    return sorted(tmp.glob("archy-at-ref-*"))


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP, signal.SIGKILL])
def test_the_next_checkout_removes_what_a_killed_run_left(
    repo: Path, tmp: Path, holder: subprocess.Popen[str], sig: signal.Signals
):
    holder.send_signal(sig)
    holder.wait()
    assert len(_checkouts(tmp)) == 1

    with checkout_at(repo, "HEAD"):
        pass

    assert _checkouts(tmp) == []


def test_a_checkout_still_in_use_is_left_alone(
    repo: Path, tmp: Path, holder: subprocess.Popen[str]
):
    theirs = _checkouts(tmp)

    with checkout_at(repo, "HEAD"):
        assert theirs[0] in _checkouts(tmp)

    assert _checkouts(tmp) == theirs
    assert (theirs[0] / "tree" / "repo" / "m.py").exists()


def test_only_this_users_locked_directories_are_swept(
    repo: Path, tmp: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    unmarked = tmp / "archy-at-ref-unmarked"
    unmarked.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / ".archy-lock").write_text("")
    (elsewhere / "tree").mkdir()
    (tmp / "archy-at-ref-link").symlink_to(elsewhere)

    with checkout_at(repo, "HEAD"):
        pass

    assert unmarked.exists()
    assert (elsewhere / "tree").exists()

    stale = tmp / "archy-at-ref-stale"
    stale.mkdir()
    (stale / ".archy-lock").write_text("")
    uid = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: uid + 1)

    with checkout_at(repo, "HEAD"):
        pass

    assert stale.exists()


def test_a_checkout_that_could_not_be_deleted_stays_marked(
    repo: Path, tmp: Path, monkeypatch: pytest.MonkeyPatch
):
    stale = tmp / "archy-at-ref-stale"
    (stale / "tree").mkdir(parents=True)
    (stale / ".archy-lock").write_text("")
    real = shutil.rmtree

    def refuse_the_tree(path: Path, ignore_errors: bool = False) -> None:
        if path != stale / "tree":
            real(path, ignore_errors=ignore_errors)

    monkeypatch.setattr(shutil, "rmtree", refuse_the_tree)
    with checkout_at(repo, "HEAD"):
        pass

    assert (stale / ".archy-lock").exists()


def test_a_repository_folder_named_like_the_lock_still_checks_out(tmp_path: Path, tmp: Path):
    root = tmp_path / ".archy-lock"
    root.mkdir()
    (root / "m.py").write_text("")
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")

    with checkout_at(root, "HEAD") as base:
        assert (base / "m.py").exists()
