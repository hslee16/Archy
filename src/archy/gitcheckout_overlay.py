"""The files `git archive` leaves out that the current scan still reads (#1231).

`git archive` honours `export-ignore` and carries neither gitignored files nor
submodule contents, while the current side of `diff --since` scans the working
directory as it is. A gitignored `gen/` package, an export-ignored directory or
a checked-out submodule that holds a cycle therefore looked "new" against a
baseline that had never seen it, and `--strict` failed a clean tree for good.

The baseline gets those Python files from where they sit: a tracked
export-ignored file from the ref itself, an ignored or submodule file from disk.
A disk copy never replaces a file already written, so a file tracked at the ref keeps
its content there even when it has since been untracked and ignored. The scan reads
Python and `archy.yaml` only, so nothing else is copied.

archy:owns        overlay_unarchived, through_link
archy:mirrored-by through_link -> archy.gitcheckout, archy.gitcheckout_unfiltered
"""

from __future__ import annotations

import contextlib
import os
import subprocess
from pathlib import Path

from archy.gitcmd import git_command, git_env
from archy.graph_models import DEFAULT_IGNORED_DIRS
from archy.source_files import RefusedFileError, read_source

_SUBMODULE_MODE = "160000"


def _wanted(rel: str) -> bool:
    """True for a file the scan reads, outside the directories every scan skips."""
    parts = rel.split("/")
    if DEFAULT_IGNORED_DIRS.intersection(parts[:-1]):
        return False
    return parts[-1].endswith((".py", ".pyi")) or parts[-1] == "archy.yaml"


def _git(repo: Path, *args: str) -> bytes:
    proc = subprocess.run(git_command(repo, *args), capture_output=True, env=git_env())
    return proc.stdout if proc.returncode == 0 else b""


def _names(raw: bytes) -> list[str]:
    return [n.decode("utf-8", "surrogateescape") for n in raw.split(b"\0") if n]


def overlay_unarchived(repo: Path, ref: str, into: Path) -> None:
    """Add to `into` (the extracted `ref`) the files its archive left out."""
    tracked, submodules = _tree_entries(repo, ref)
    for name in tracked:
        if _wanted(name) and _is_free(into, name):
            _write(into / name, _git(repo, "show", f"{ref}:{name}"))
    ignored = _names(_git(repo, "ls-files", "-z", "--others", "--ignored", "--exclude-standard"))
    on_disk = [*ignored, *(n for sub in submodules for n in _walk(repo, sub))]
    for name in on_disk:
        _copy_from_disk(repo, name, into)


def _tree_entries(repo: Path, ref: str) -> tuple[list[str], list[str]]:
    """`(files, submodule paths)` in the tree at `ref`."""
    files: list[str] = []
    submodules: list[str] = []
    for entry in _names(_git(repo, "ls-tree", "-r", "-z", ref)):
        meta, _, name = entry.partition("\t")
        is_submodule = meta.split(" ", 1)[0] == _SUBMODULE_MODE
        (submodules if is_submodule else files).append(name)
    return files, submodules


def _walk(repo: Path, relative_dir: str) -> list[str]:
    """Repo-relative paths of the scanned files under a checked-out submodule."""
    found: list[str] = []
    for current, dirs, files in os.walk(repo / relative_dir):
        dirs[:] = [d for d in dirs if d not in DEFAULT_IGNORED_DIRS]
        rel_dir = Path(current).relative_to(repo).as_posix()
        found.extend(f"{rel_dir}/{f}" for f in files)
    return found


def _copy_from_disk(repo: Path, name: str, into: Path) -> None:
    source = repo / name
    if source.is_dir() and not source.is_symlink():
        # `git ls-files --others --ignored` reports a nested repository as one
        # directory entry (`vlib/`), not the files inside it. Expand it so a
        # clean tree does not compare its nested package as all-new (#1624).
        for nested in _walk(repo, name.rstrip("/")):
            _copy_from_disk(repo, nested, into)
        return
    if not _wanted(name) or not _is_free(into, name):
        return
    # Links leaving the repository, and non-regular or oversized files, are left out.
    with contextlib.suppress(OSError, RefusedFileError):
        _write(into / name, read_source(source, inside=repo))


def through_link(into: Path, name: str) -> bool:
    """True when a directory on the way to `name` under `into` is a link."""
    parents = Path(name).parents
    return any((into / parent).is_symlink() for parent in parents if parent.parts)


def _is_free(into: Path, name: str) -> bool:
    """True when `name` can be created: nothing is there, not even a dangling link,
    and no link would carry the write elsewhere. Raises OSError for a link loop,
    which leaves the copy unscannable."""
    target = into / name
    if target.is_symlink():
        with contextlib.suppress(FileNotFoundError):
            target.stat()
    return not os.path.lexists(target) and not through_link(into, name)


def _write(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
