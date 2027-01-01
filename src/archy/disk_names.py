"""A name git reported, spelled as the file system holds it (#1626).

With `core.precomposeunicode`, the macOS default, git reports the composed (NFC) form
of a name that is decomposed (NFD) on disk, so it matches no scanned file. Only what
lies below the scanned directory is respelled: that directory keeps the caller's
spelling, which the scanned paths share. The same applies when git reports the
on-disk case of a directory the caller typed in another case (#1950).

archy:owns        DiskNames, on_disk
archy:mirrored-by DiskNames -> archy.coupling, archy.gitlog, on_disk -> archy.affected,
                  archy.gitlog, archy.mcp_runs_core
"""

from __future__ import annotations

import errno
import os
import unicodedata
from collections.abc import Iterable
from pathlib import Path


def on_disk(path: Path) -> bool:
    """Whether `path` exists, where a name too long for this filesystem does not.

    git stores a path of any length. Before Python 3.14 `exists()` raises for a
    name the filesystem could never hold; from 3.14 it answers False. This is
    the 3.14 answer on every version, for names archy did not take from a
    directory listing (#1873).
    """
    try:
        return path.exists()
    except OSError as exc:
        if exc.errno != errno.ENAMETOOLONG:
            raise
        return False


def _composed(parts: Iterable[str]) -> list[str]:
    return [unicodedata.normalize("NFC", part) for part in parts]


class DiskNames:
    """One pass over git's names, listing each directory once."""

    def __init__(self, base: Path) -> None:
        self._base = base
        self._prefixes: dict[tuple[str, ...], Path | None] = {}
        self._folders: dict[Path, dict[str, str]] = {}

    def _entry(self, folder: Path, name: str) -> str:
        """The entry of `folder` that `name` means: itself, else one equal once composed."""
        if folder not in self._folders:
            try:
                entries = os.listdir(folder)
            except OSError:
                entries = []
            # An exact name wins over another that composes to the same one.
            composed = dict(zip(_composed(entries), entries, strict=True))
            self._folders[folder] = composed | {entry: entry for entry in entries}
        found = self._folders[folder]
        return found.get(name) or found.get(_composed([name])[0], name)

    def spell(self, relative: str) -> str:
        """`relative` (POSIX, under the base) with each part as the disk lists it.

        A part that is not on disk, such as a deleted file, is left as given.
        """
        if relative.isascii():
            return relative
        parts: list[str] = []
        for part in relative.split("/"):
            parts.append(self._entry(self._base.joinpath(*parts), part))
        return "/".join(parts)

    def prefix_of(self, target: Path) -> Path | None:
        """The base in target's spelling, if target lies under it."""
        depth = len(self._base.parts)
        prefix = target.parts[:depth]
        if prefix == self._base.parts:
            return self._base
        if len(prefix) < depth:
            return None
        # Check each spelling once, on the directory: the file may have been deleted.
        if prefix not in self._prefixes:
            candidate = Path(*prefix)
            try:
                self._prefixes[prefix] = candidate if candidate.samefile(self._base) else None
            except OSError:
                self._prefixes[prefix] = None
        return self._prefixes[prefix]

    def locate(self, target: Path) -> Path:
        """`target` under the base as the base and the disk spell it; else unchanged."""
        prefix = self.prefix_of(target)
        if prefix is None or (prefix.parts == self._base.parts and str(target).isascii()):
            return target
        below = "/".join(target.parts[len(prefix.parts) :])
        return self._base / self.spell(below) if below else self._base
