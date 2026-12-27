"""Checks on the files archy keeps under a project's `.archy/` directory.

`.archy/` arrives with whatever repository is scanned, so nothing in it is
trusted: a link there would send a write somewhere else, and a parse cache that
came with the checkout would be read back as archy's own work.

archy:owns        UnsafeStatePathError, guard_cache_file, guard_output_link,
                  guard_state_dir, guard_state_file
archy:mirrored-by guard_state_file -> archy.cli_history, archy.diff, archy.history
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from archy.gitcmd import git_command, git_env
from archy.source_files import RefusedFileError, read_capped, read_source

STATE_DIR = ".archy"
# Far past any real snapshot or history, and small enough to hold in memory.
MAX_STATE_BYTES = 256 * 1024 * 1024
_SQLITE_SIDECARS = ("-journal", "-wal", "-shm")


class UnsafeStatePathError(ValueError):
    """archy will not use a `.archy/` path, and the message says why.

    A `ValueError` so the MCP tool boundary passes the reason on to the agent.
    """


def guard_state_dir(path: Path) -> None:
    """Refuse `path` when the `.archy/` directory holding it is not a real directory.

    A path that is not directly inside a `.archy/` was named by the caller and
    is left alone.
    """
    directory = path.parent
    if directory.name.casefold() != STATE_DIR:
        return
    expected = directory.parent.resolve() / directory.name
    # `resolve()` also follows a Windows junction, which `is_symlink` misses.
    moved = directory.exists() and str(directory.resolve()).casefold() != str(expected).casefold()
    if directory.is_symlink() or moved:
        raise UnsafeStatePathError(
            f"{directory} is a link to {directory.resolve()}, so archy will not use it. "
            f"Replace it with a real directory."
        )


def guard_state_file(path: Path) -> None:
    """Refuse to write `path` through a link, at the file or at its `.archy/`."""
    guard_state_dir(path)
    if path.parent.name.casefold() == STATE_DIR and path.is_symlink():
        raise UnsafeStatePathError(
            f"{path} is a symlink to {path.resolve()}, so archy will not use it. Delete the link."
        )


def read_saved(path: Path) -> bytes:
    """The bytes of a snapshot, history or baseline file, never an unbounded read.

    Under `.archy/` the file must be an ordinary one reached without a link. A
    path the caller named elsewhere may be a pipe, and is only capped.
    """
    try:
        if path.parent.name.casefold() == STATE_DIR:
            guard_state_file(path)
            return read_source(path, limit=MAX_STATE_BYTES)
        return read_capped(path, MAX_STATE_BYTES)
    except RefusedFileError as exc:
        raise UnsafeStatePathError(f"{path} was not read: {exc}") from exc


def guard_output_link(path: Path) -> None:
    """Refuse to write a named output through a link that leaves its directory.

    The documented baseline is committed to the repository, so a link at that name
    can arrive with a checkout.
    """
    if not path.is_symlink() or path.resolve().is_relative_to(path.parent.resolve()):
        return
    raise UnsafeStatePathError(
        f"{path} is a symlink to {path.resolve()}, so archy will not write it. "
        "Delete the link, or name the target itself."
    )


def guard_cache_file(path: Path) -> None:
    """`guard_state_file` for the parse cache and its SQLite sidecars.

    The cache is also refused when git tracks it: its rows are trusted by
    content hash, so one that came with the checkout would decide what the
    scan reports. In a repository git cannot answer for, the cache is deleted
    and rebuilt instead.
    """
    guard_state_file(path)
    for suffix in _SQLITE_SIDECARS:
        guard_state_file(path.with_name(path.name + suffix))
    if path.parent.name.casefold() != STATE_DIR or not path.exists():
        return
    tracked = _tracked_by_git(path)
    if tracked is None:
        for stale in (path, *(path.with_name(path.name + s) for s in _SQLITE_SIDECARS)):
            stale.unlink(missing_ok=True)
    elif tracked:
        raise UnsafeStatePathError(
            f"{path} is tracked by git, and archy will not read a parse cache that came with "
            f"the repository. Remove it with `git rm -rf {STATE_DIR}/{path.name}`."
        )


def _tracked_by_git(path: Path) -> bool | None:
    """Whether git tracks `path`, or `.archy` itself (a submodule), under any letter case.

    None when the project is in a repository and git could not say.
    """
    try:
        listed = subprocess.run(
            git_command(path.parent.parent, "ls-files", "-z", "--", f":(icase){STATE_DIR}"),
            capture_output=True,
            env=git_env(),
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        project = path.parent.parent.resolve()
        inside = any((above / ".git").exists() for above in (project, *project.parents))
        return None if inside else False
    wanted = {STATE_DIR.encode(), f"{STATE_DIR}/{path.name}".casefold().encode()}
    return any(entry.lower() in wanted for entry in listed.split(b"\0"))
