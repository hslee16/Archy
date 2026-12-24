"""A scan of a git ref's checkout keeps no manager, watcher or connection (#1233)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from archy.mcp_runs import _MANAGERS, run_diff, run_score_comparison
from tests.git_helpers import git, init_git_repo


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    init_git_repo(root)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "a.py").write_text("X = 1\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def _held() -> tuple[int, int]:
    # The current tree's own manager may have a debounce `Timer` alive for a moment
    # after a file event; it is that manager's, bounded at one, and not what a leaked
    # ref-scan manager looks like (an Observer thread), so it is not counted.
    threads = [t for t in threading.enumerate() if not isinstance(t, threading.Timer)]
    return len(_MANAGERS), len(threads)


def test_the_manager_the_current_scan_needs_is_the_only_one_kept(project: Path):
    """The fixture reaches the warm path: a plain current-tree call does create a manager."""
    run_diff(project, since="HEAD")
    assert len(_MANAGERS) == 1


@pytest.mark.parametrize("call", ["diff", "compare_to"])
def test_repeated_ref_calls_hold_nothing_more(project: Path, call: str):
    def once() -> None:
        if call == "diff":
            run_diff(project, since="HEAD")
        else:
            run_score_comparison(project, "HEAD")

    once()  # the current tree's own manager is created here, once
    before = _held()
    for _ in range(4):
        once()
    managers, threads = _held()
    assert managers == before[0]
    # Unrelated threads from earlier tests may exit meanwhile; a leak only adds.
    assert threads <= before[1]
