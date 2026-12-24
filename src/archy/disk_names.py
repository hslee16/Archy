"""A name git reported, spelled as the file system holds it (#1626).

With `core.precomposeunicode`, the macOS default, git reports the composed (NFC) form
of a name that is decomposed (NFD) on disk, so it matches no scanned file.

archy:owns        disk_spelling
"""

from __future__ import annotations

import os
import unicodedata
from pathlib import Path


def _entry(folder: Path, name: str) -> str:
    """The entry of `folder` that `name` means: itself, else one equal once composed."""
    try:
        entries = os.listdir(folder)
    except OSError:
        return name
    if name in entries:
        return name
    wanted = unicodedata.normalize("NFC", name)
    return next((e for e in entries if unicodedata.normalize("NFC", e) == wanted), name)


def disk_spelling(base: Path, relative: str) -> str:
    """`relative` (POSIX, under `base`) with each part as the disk lists it.

    A part that is not on disk, such as a deleted file, is left as given.
    """
    if relative.isascii():
        return relative
    parts: list[str] = []
    for part in relative.split("/"):
        parts.append(_entry(base.joinpath(*parts), part))
    return "/".join(parts)
