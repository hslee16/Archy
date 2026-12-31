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
Python and `archy.yaml` only, so nothing else is copied, and a directory that both
today's `exclude:` and the ref's leave out is not entered (#1921).

archy:owns        overlay_unarchived, through_link
archy:mirrored-by through_link -> archy.gitcheckout, archy.gitcheckout_unfiltered
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from archy.gitcmd import run_git
from archy.graph_models import DEFAULT_IGNORED_DIRS
from archy.layers_models import LayerConfigError
from archy.scan_config import graph_kwargs
from archy.source_files import RefusedFileError, read_source

_SUBMODULE_MODE = "160000"


class _Skips(BaseModel):
    """The directories neither scan reads."""

    model_config = ConfigDict(frozen=True)

    # The project folder within the repository; `exclude:` names apply below it.
    project: tuple[str, ...] = ()
    excluded: frozenset[str] = frozenset()

    def directory(self, parts: list[str]) -> bool:
        if DEFAULT_IGNORED_DIRS.intersection(parts):
            return True
        depth = len(self.project)
        under = tuple(parts[:depth]) == self.project
        return under and bool(self.excluded.intersection(parts[depth:]))


_NO_SKIPS = _Skips()


def _wanted(rel: str, skips: _Skips) -> bool:
    """True for a file a scan reads, outside the directories both leave out."""
    *folders, name = rel.split("/")
    if skips.directory(folders):
        return False
    return name.endswith((".py", ".pyi")) or name == "archy.yaml"


def _excluded_by(folder: Path) -> frozenset[str]:
    """The directory names the archy.yaml governing `folder` excludes. One that does
    not load excludes nothing here; the scan itself reports it."""
    try:
        return frozenset(graph_kwargs(folder).get("ignored_dirs", frozenset()))
    except (LayerConfigError, OSError, ValueError):
        return frozenset()


def _git(repo: Path, *args: str) -> bytes:
    proc = run_git(repo, *args)
    return proc.stdout if proc.returncode == 0 else b""


def _names(raw: bytes) -> list[str]:
    return [n.decode("utf-8", "surrogateescape") for n in raw.split(b"\0") if n]


def overlay_unarchived(repo: Path, ref: str, into: Path, project: Path) -> None:
    """Add to `into` (the extracted `ref`) the files its archive left out."""
    tracked, submodules = _tree_entries(repo, ref)
    for name in tracked:
        if _wanted(name, _NO_SKIPS) and _is_free(into, name):
            _write(into / name, _git(repo, "show", f"{ref}:{name}"))
    # Read after the tracked files, so that an export-ignored archy.yaml counts.
    excluded = _excluded_by(repo / project) & _excluded_by(into / project)
    skips = _Skips(project=project.parts, excluded=excluded)
    # `--directory` lists a wholly ignored directory once, so a skipped one is never
    # listed file by file.
    ignored = _names(
        _git(repo, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory")
    )
    for name in [*ignored, *(f"{sub}/" for sub in submodules)]:
        _copy_from_disk(repo, name, into, skips)
    for name in tracked:
        _copy_link_target(repo, name, into)


def _dangles(path: Path) -> bool:
    return path.is_symlink() and not path.exists()


def _copy_link_target(repo: Path, name: str, into: Path) -> None:
    """Copy the file a tracked link points at when a skipped directory left the link
    dangling, so that the scan does not report a link that is fine."""
    link = into / name
    if not name.endswith((".py", ".pyi")) or not _dangles(link):
        return
    with contextlib.suppress(OSError, ValueError, RuntimeError):
        target = (repo / name).resolve(strict=True).relative_to(repo.resolve())
        _copy_from_disk(repo, target.as_posix(), into)


def _tree_entries(repo: Path, ref: str) -> tuple[list[str], list[str]]:
    """`(files, submodule paths)` in the tree at `ref`."""
    files: list[str] = []
    submodules: list[str] = []
    for entry in _names(_git(repo, "ls-tree", "-r", "-z", ref)):
        meta, _, name = entry.partition("\t")
        is_submodule = meta.split(" ", 1)[0] == _SUBMODULE_MODE
        (submodules if is_submodule else files).append(name)
    return files, submodules


def _walk(repo: Path, relative_dir: str, skips: _Skips) -> list[str]:
    """Repo-relative paths of the files under `relative_dir`, skipped directories aside."""
    found: list[str] = []
    for current, dirs, files in os.walk(repo / relative_dir):
        rel_dir = Path(current).relative_to(repo).as_posix()
        dirs[:] = [d for d in dirs if not skips.directory([*rel_dir.split("/"), d])]
        found.extend(f"{rel_dir}/{f}" for f in files)
    return found


def _copy_from_disk(repo: Path, name: str, into: Path, skips: _Skips = _NO_SKIPS) -> None:
    if name.endswith("/"):
        # git lists a directory (ignored whole, a nested repository) with a slash;
        # a submodule is given one. Expand it (#1624).
        folder = name.rstrip("/")
        if not skips.directory(folder.split("/")):
            for nested in _walk(repo, folder, skips):
                _copy_from_disk(repo, nested, into, skips)
        return
    if not _wanted(name, skips) or not _is_free(into, name):
        return
    source = repo / name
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
