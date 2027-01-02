"""Keeps the output of a whole-history `git log` between calls (#1995).

archy:owns        history_log
archy:mirrored-by history_log -> archy.coupling, archy.gitlog
"""

from __future__ import annotations

import hashlib
import os
from functools import lru_cache
from pathlib import Path

from archy.gitcmd import GitFailed, run_git_text

# In the common git directory, and in the work tree: what can change a log of
# one commit, apart from that commit and git's configuration.
_GIT_FILES = ("shallow", "info/grafts", "info/attributes", "packed-refs", "refs/replace")
_REFTABLE = "reftable/tables.list"
_TREE_FILES = (".gitattributes", ".gitmodules")


def history_log(repo_root: Path, args: tuple[str, ...]) -> str:
    """The output of a `git log` over the whole history of HEAD, by `args`.

    Kept in memory until HEAD, or what decides how it is read, changes: on a
    large project the server spent seconds reading the same history on every
    call (#1995). Not for a window: `--since` counts back from now, and a ref
    can move.

    An attributes file below the top of the work tree, or one outside the
    repository, is not watched; editing one shows after the next commit.
    """
    state = _history_state(repo_root)
    if state is None:
        return run_git_text(repo_root, *args, check=True).stdout
    return _kept_log(repo_root, args, state)


@lru_cache(maxsize=8)
def _kept_log(repo_root: Path, args: tuple[str, ...], state: tuple[object, ...]) -> str:
    # By commit, so a HEAD moving during the read is not kept under another.
    return run_git_text(repo_root, *args, str(state[0]), check=True).stdout


def _history_state(repo_root: Path) -> tuple[object, ...] | None:
    """The HEAD commit, git's configuration and the file stamps, or None when unknown."""
    try:
        found = run_git_text(repo_root, "rev-parse", "--git-common-dir", "HEAD", check=True)
        common, head = found.stdout.splitlines()
        # Every file it comes from, includes and the environment among them.
        config = run_git_text(repo_root, "config", "--list", "-z", check=True).stdout
        watched = [repo_root / common / name for name in (*_GIT_FILES, _REFTABLE)]
        watched += [repo_root / name for name in _TREE_FILES]
        digest = hashlib.sha256(config.encode("utf-8", "surrogateescape")).hexdigest()
        return (head, digest, *(_stamp(path) for path in watched))
    except (GitFailed, ValueError, OSError):
        return None


def _stamp(path: Path) -> tuple[int, int, int] | None:
    try:
        found = os.stat(path)
    except FileNotFoundError:
        return None
    return found.st_mtime_ns, found.st_size, found.st_ino
