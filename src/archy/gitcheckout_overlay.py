"""The files `git archive` leaves out that the current scan still reads (#1231).

`git archive` honours `export-ignore` and carries neither gitignored files nor
submodule contents, while the current side of `diff --since` scans the working
directory as it is. A gitignored `gen/` package, an export-ignored directory or
a checked-out submodule that holds a cycle therefore looked "new" against a
baseline that had never seen it, and `--strict` failed a clean tree for good.

The baseline gets those Python files from where they sit: a tracked
export-ignored file from the ref itself, an ignored or submodule file from disk.
Only files the archive could not have written are copied from disk (ignored files are
untracked, submodule files are not in the parent's tree), so a tracked file keeps its
content at the ref. The scan reads Python and `archy.yaml` only, so nothing
else is copied.

archy:owns        overlay_unarchived
"""

from __future__ import annotations

import contextlib
import os
import subprocess
from pathlib import Path

from archy.graph_models import DEFAULT_IGNORED_DIRS

_SUBMODULE_MODE = "160000"


def _wanted(rel: str) -> bool:
    """True for a file the scan reads, outside the directories every scan skips."""
    parts = rel.split("/")
    if DEFAULT_IGNORED_DIRS.intersection(parts[:-1]):
        return False
    return parts[-1].endswith((".py", ".pyi")) or parts[-1] == "archy.yaml"


def _git(repo: Path, *args: str) -> bytes:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    return proc.stdout if proc.returncode == 0 else b""


def _names(raw: bytes) -> list[str]:
    return [n.decode("utf-8", "surrogateescape") for n in raw.split(b"\0") if n]


def overlay_unarchived(repo: Path, ref: str, into: Path) -> None:
    """Add to `into` (the extracted `ref`) the files its archive left out."""
    tree = _git(repo, "ls-tree", "-r", "-z", ref)
    submodules: list[str] = []
    tracked: list[str] = []
    for entry in _names(tree):
        meta, _, name = entry.partition("\t")
        mode = meta.split(" ", 1)[0]
        (submodules if mode == _SUBMODULE_MODE else tracked).append(name)
    for name in tracked:
        if _wanted(name) and not (into / name).exists():
            _write(into / name, _git(repo, "show", f"{ref}:{name}"))
    ignored = _names(_git(repo, "ls-files", "-z", "--others", "--ignored", "--exclude-standard"))
    for name in ignored:
        _copy_from_disk(repo, name, into)
    for submodule in submodules:
        for name in _walk(repo, submodule):
            _copy_from_disk(repo, name, into)


def _walk(repo: Path, relative_dir: str) -> list[str]:
    """Repo-relative paths of the scanned files under a checked-out submodule."""
    found: list[str] = []
    for current, dirs, files in os.walk(repo / relative_dir):
        dirs[:] = [d for d in dirs if d not in DEFAULT_IGNORED_DIRS]
        rel_dir = Path(current).relative_to(repo).as_posix()
        found.extend(f"{rel_dir}/{f}" for f in files)
    return found


def _copy_from_disk(repo: Path, name: str, into: Path) -> None:
    target = into / name
    source = repo / name
    if _wanted(name) and source.is_file():
        with contextlib.suppress(OSError):
            _write(target, source.read_bytes())


def _write(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
