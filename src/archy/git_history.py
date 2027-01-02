"""Keeps the output of a whole-history `git log` between calls (#1995).

archy:owns        history_log
archy:mirrored-by history_log -> archy.coupling, archy.gitlog
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from archy.gitcmd import GitFailed, run_git_text

# What decides, beside the HEAD commit, which history a log of it reads.
_HISTORY_FILES = (
    "config",
    "shallow",
    "info/grafts",
    "packed-refs",
    "refs/replace",
    "reftable/tables.list",
)


def history_log(repo_root: Path, args: tuple[str, ...]) -> str:
    """The output of a `git log` over the whole history of HEAD, by `args`.

    Kept in memory until HEAD, or what it leads to, changes: on a large project
    the server spent seconds reading the same history on every call (#1995).
    Not for a window: `--since` counts back from now, and a ref can move.
    """
    state = _history_state(repo_root)
    if state is None:
        return run_git_text(repo_root, *args, check=True).stdout
    text = _kept_log(repo_root, args, state)
    # HEAD may have moved during the read, which would leave a newer history
    # kept under the older commit.
    if _history_state(repo_root) != state:
        _kept_log.cache_clear()
    return text


@lru_cache(maxsize=8)
def _kept_log(repo_root: Path, args: tuple[str, ...], state: tuple[object, ...]) -> str:
    return run_git_text(repo_root, *args, check=True).stdout


def _history_state(repo_root: Path) -> tuple[object, ...] | None:
    """The HEAD commit and the stamps of `_HISTORY_FILES`, or None when unknown."""
    try:
        found = run_git_text(repo_root, "rev-parse", "--git-common-dir", "HEAD", check=True)
        common, head = found.stdout.splitlines()
        return (head, *(_stamp(repo_root / common / name) for name in _HISTORY_FILES))
    except (GitFailed, ValueError, OSError):
        return None


def _stamp(path: Path) -> tuple[int, int, int] | None:
    try:
        found = os.stat(path)
    except FileNotFoundError:
        return None
    return found.st_mtime_ns, found.st_size, found.st_ino
