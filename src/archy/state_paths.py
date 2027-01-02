"""Checks on the files archy keeps under a project's `.archy/` directory.

`.archy/` arrives with whatever repository is scanned, so nothing in it is
trusted: a link there would send a write somewhere else, and a parse cache that
came with the checkout would be read back as archy's own work.

archy:owns        UnsafeStatePathError, guard_cache_file, guard_output_link,
                  guard_state_dir, guard_state_file, guard_state_output, inert_text,
                  is_unusable_path, loads_finite, printable, read_saved,
                  reject_forging_strings, unusable_path_message
archy:mirrored-by UnsafeStatePathError -> archy.cli_app, archy.dsm_io,
                  guard_state_file -> archy.cli_history, archy.history,
                  archy.mcp_runs_core, inert_text -> archy.cli_app, archy.cli_check,
                  archy.cli_graph, archy.cli_history, archy.cli_render_github,
                  is_unusable_path -> archy.cli_app, archy.mcp,
                  printable -> archy.cli_render_common, archy.trend,
                  read_saved -> archy.diff, archy.dsm_io, archy.history,
                  reject_forging_strings -> archy.diff, archy.dsm_io,
                  unusable_path_message -> archy.cli_app, archy.mcp
"""

from __future__ import annotations

import errno
import json
import math
import os
from pathlib import Path
from typing import TypeVar

from click import unstyle

from archy.gitcmd import GitFailed, git_env, run_git
from archy.source_files import RefusedFileError, read_capped, read_source

STATE_DIR = ".archy"
# Far past any real snapshot or history, and small enough to hold in memory.
MAX_STATE_BYTES = 256 * 1024 * 1024
_SQLITE_SIDECARS = ("-journal", "-wal", "-shm")


# Caches this process has already thrown away and now owns.
_rebuilt: set[Path] = set()

_Payload = TypeVar("_Payload")


_PATH_ERROR_LABELS: dict[type[OSError], str] = {
    # Such as a scan root that can be listed but not entered (#1099).
    PermissionError: "permission denied",
    # A file can occupy the .archy directory needed by snapshot or score --record.
    FileExistsError: "path already exists",
    IsADirectoryError: "is a directory",
}


# What the path or the disk under it is, as opposed to what archy did. Read with
# `getattr` because Windows lacks some of the names.
_PATH_ERRNOS = frozenset(
    getattr(errno, name)
    for name in ("ENAMETOOLONG", "ELOOP", "ENOTDIR", "EROFS", "ENOSPC", "EDQUOT", "ESTALE")
    if hasattr(errno, name)
)


def is_unusable_path(exc: OSError) -> bool:
    """Whether `exc` says the system would not let archy use a path.

    The three labelled kinds, and the errnos that describe a path or its disk: a
    name too long, a link loop, a file where a directory was meant, a read-only
    or full disk, a stale mount (#1873). Not every `OSError`: "argument list too
    long" from running git, a bad descriptor or too many open files is archy's
    own doing, and a one-line refusal would hide where it happened.
    """
    return isinstance(exc, tuple(_PATH_ERROR_LABELS)) or exc.errno in _PATH_ERRNOS


def unusable_path_message(exc: OSError) -> str:
    """One line for a path the system would not let archy use.

    For the errors `is_unusable_path` accepts. Three were given a label one
    ticket at a time (#1099, #1620); the rest use the system's own words, and
    the error's own text when it names no path.
    """
    labels = (text for kind, text in _PATH_ERROR_LABELS.items() if isinstance(exc, kind))
    label = next(labels, None)
    if label is not None:
        return f"{label}: {exc.filename or exc}"
    if exc.strerror is None or not exc.filename:
        return str(exc)
    return f"{exc.strerror}: {exc.filename}"


class UnsafeStatePathError(ValueError):
    """archy will not use a `.archy/` path, and the message says why.

    A `ValueError` so the MCP tool boundary passes the reason on to the agent.
    """


def _in_state_dir(path: Path) -> bool:
    return path.parent.name.casefold() == STATE_DIR


def _forges_output(value: str) -> bool:
    """A line break, terminal escape or CI log command in a saved value."""
    breaks = any(c in value for c in "\n\r\x1b\u2028\u2029")
    return breaks or value.lstrip().startswith("::") or "##[" in value


def printable(value: str) -> str:
    """`value` as one inert piece of a text report: escaped when it could forge output."""
    return repr(value).replace("##[", "## [") if _forges_output(value) else value


def inert_text(text: str) -> str:
    """`text` with no line the Actions runner would read as a workflow command.

    Text reports carry layer names, reasons and paths from the analysed project. The
    runner trims a line before looking for `::`, and reads `##[` anywhere in one.
    """
    # Click drops colour codes from output that is not a terminal, which would
    # uncover a `::` behind one, so none are left for it to drop.
    text = unstyle(text).replace("\x1b", "^[")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(
        f"| {line}" if line.lstrip().startswith("::") else line for line in lines
    ).replace("##[", "## [")


def loads_finite(text: str | bytes) -> object:
    """`json.loads` that refuses `NaN`, `Infinity` and a decimal literal too large for a
    float, which would be computed with and printed as `+nan` or `-inf` (#1925)."""
    return json.loads(text, parse_constant=_finite, parse_float=_finite)


def _finite(literal: str) -> float:
    value = float(literal)
    if not math.isfinite(value):
        raise ValueError(f"`{literal}` is not a finite number")
    return value


def reject_forging_strings(path: Path, payload: _Payload) -> _Payload:
    """`payload`, refused when a string in it would start its own output line.

    Snapshots are committed, and their names are printed as they are.
    """
    pending: list[object] = [payload]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend((*item, *item.values()))
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str) and _forges_output(item):
            raise UnsafeStatePathError(
                f"{path} holds a line break or log command inside a value, so it was not used"
            )
    return payload


def guard_state_dir(path: Path) -> None:
    """Refuse `path` when the `.archy/` directory holding it is not a real directory.

    A path that is not directly inside a `.archy/` was named by the caller and
    is left alone.
    """
    directory = path.parent
    if not _in_state_dir(path):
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
    if _in_state_dir(path) and path.is_symlink():
        raise UnsafeStatePathError(
            f"{path} is a symlink to {path.resolve()}, so archy will not use it. Delete the link."
        )


def read_saved(path: Path) -> bytes:
    """The bytes of a snapshot, history or baseline file, never an unbounded read.

    Under `.archy/` the file must be an ordinary one reached without a link. A
    path the caller named elsewhere may be a pipe, and is only capped.
    """
    try:
        if _in_state_dir(path):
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


def guard_state_output(path: Path) -> None:
    """Both refusals for a write to a path the caller may have named."""
    guard_state_file(path)
    guard_output_link(path)


def guard_cache_file(path: Path) -> None:
    """`guard_state_file` for the parse cache and its SQLite sidecars.

    The cache is also refused when git tracks it: its rows are trusted by
    content hash, so one that came with the checkout would decide what the
    scan reports. In a repository git cannot answer for, the cache is deleted
    and rebuilt instead.
    """
    guard_state_file(path)
    files = (path, *(path.with_name(path.name + suffix) for suffix in _SQLITE_SIDECARS))
    for sidecar in files[1:]:
        guard_state_file(sidecar)
    if not _in_state_dir(path):
        return
    tracked = _tracked_by_git(path)
    if tracked is None:
        _delete_once(path, files)
    elif tracked:
        raise UnsafeStatePathError(
            f"{path} is tracked by git, and archy will not read a parse cache that came with "
            f"the repository. Remove it with `git rm -rf {STATE_DIR}/{path.name}`."
        )


def _delete_once(path: Path, files: tuple[Path, ...]) -> None:
    """Delete the cache at `path` and its sidecars, once per process."""
    # After that the files are the ones this process wrote.
    if path.resolve() in _rebuilt:
        return
    for stale in files:
        stale.unlink(missing_ok=True)
    # Only now: a delete that failed must be tried again.
    _rebuilt.add(path.resolve())


# Characters an HFS+ volume leaves out when it compares two names.
_IGNORABLE = dict.fromkeys(
    (*range(0x200C, 0x2010), *range(0x202A, 0x202F), *range(0x206A, 0x2070), 0xFEFF)
)


def _folded(name: str) -> str:
    return name.translate(_IGNORABLE).casefold()


def _listed(top: Path) -> list[str] | None:
    """Every path git tracks in the work tree at `top`, or None when it cannot say.

    All of them: no pathspec matches every spelling a filesystem opens as `.archy`.
    """
    env = git_env()
    # Of another repository when a hook runs this in a submodule or beside it.
    for name in ("GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(name, None)
    try:
        listed = run_git(top, "ls-files", "-z", "--", check=True, env=env)
    except (OSError, GitFailed):
        return None
    return os.fsdecode(listed.stdout).split("\0")


def _is_this_cache(top: Path, entry: str, cache: Path) -> bool:
    """Whether the tracked `entry` is `cache`, a sidecar of it, or the folder holding it.

    The filesystem says whether two folders are one. Comparing their names would
    not: one that ignores case or how an accent is composed opens a committed
    folder under a spelling git never listed.
    """
    parts = entry.split("/")
    if _folded(parts[-1]) in {_folded(cache.name + suffix) for suffix in ("", *_SQLITE_SIDECARS)}:
        parts = parts[:-1]
    if not parts or _folded(parts[-1]) != STATE_DIR:
        return False
    folder = top.joinpath(*parts)
    try:
        # A link is judged where it is used, by `guard_state_file`.
        return not folder.is_symlink() and os.path.samefile(folder, cache.parent)
    except OSError:
        return False


def _tracked_by_git(path: Path) -> bool | None:
    """Whether git tracks `path`, a SQLite sidecar of it, or `.archy` itself (a
    submodule).

    None when the project is in a repository and git could not say.
    """
    project = path.parent.parent.resolve()
    # Asked from the top of the work tree holding the project, and never from
    # below it: a repository committed there (`HEAD`, `config`, `objects/`) would
    # answer with its own empty index.
    top = next((d for d in (project, *project.parents) if (d / ".git").exists()), None)
    if top is None:
        return False
    listed = _listed(top)
    if listed is None:
        return None
    return any(_is_this_cache(top, entry, path) for entry in listed if entry)
