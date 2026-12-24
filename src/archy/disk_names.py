"""A name git reported, spelled as the file system holds it (#1626).

With `core.precomposeunicode`, the macOS default, git reports the composed (NFC) form
of a name that is decomposed (NFD) on disk, so it matches no scanned file. Only what
lies below the scanned directory is respelled: that directory keeps the caller's
spelling, which the scanned paths share.

archy:owns        DiskNames
archy:mirrored-by DiskNames -> archy.coupling, archy.gitlog
"""

from __future__ import annotations

import os
import unicodedata
from collections.abc import Iterable
from pathlib import Path


def _composed(parts: Iterable[str]) -> list[str]:
    return [unicodedata.normalize("NFC", part) for part in parts]


class DiskNames:
    """One pass over git's names, listing each directory once."""

    def __init__(self, base: Path) -> None:
        self._base = base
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

    def locate(self, target: Path) -> Path:
        """`target` under the base as the base and the disk spell it; else unchanged."""
        depth = len(self._base.parts)
        if str(target).isascii() or _composed(target.parts[:depth]) != _composed(self._base.parts):
            return target
        below = "/".join(target.parts[depth:])
        return self._base / self.spell(below) if below else self._base
