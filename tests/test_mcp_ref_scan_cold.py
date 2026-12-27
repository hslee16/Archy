"""A scan of a git ref's checkout keeps no manager, watcher or connection (#1233)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from watchdog.observers.api import BaseObserver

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
    # A leaked ref-scan manager looks like one more `Observer`, which `start_watching`
    # has started by the time it returns. Other threads are not counted: watchdog's
    # emitters and a debounce `Timer` can appear later on their own (#1580).
    observers = [t for t in threading.enumerate() if isinstance(t, BaseObserver)]
    return len(_MANAGERS), len(observers)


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
    assert before[1] >= 1, "the current tree's manager is watched, so observers are countable"
    for _ in range(4):
        once()
    managers, observers = _held()
    assert managers == before[0]
    # Observers from earlier tests may exit meanwhile; a leak only adds.
    assert observers <= before[1]
