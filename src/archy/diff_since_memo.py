"""Keeps the costly part of a `diff --since` baseline between calls (#1991).

The MCP server is asked for the same ref again after every edit, and parsing and
scoring the ref's tree is most of the call. The key is what was extracted, byte
for byte, not what the ref is called: the checkout also holds ignored and
submodule files copied from disk, which change without a commit. A checkout that
cannot be read whole, or that leads outside itself, has no key and is rebuilt.

archy:owns        Kept, baseline_key
"""

from __future__ import annotations

import hashlib
import os
import stat
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Generic, TypeVar

_KEPT = 4
_CHUNK = 1024 * 1024

_Baseline = TypeVar("_Baseline")


class Kept(Generic[_Baseline]):
    """The last few baselines, by key; the one longest unused goes first."""

    def __init__(self) -> None:
        self._held: OrderedDict[str, _Baseline] = OrderedDict()
        self._lock = threading.Lock()

    def recall(self, key: str | None) -> _Baseline | None:
        """The baseline kept under `key`, if any."""
        with self._lock:
            if key is None or key not in self._held:
                return None
            self._held.move_to_end(key)
            return self._held[key]

    def keep(self, key: str | None, baseline: _Baseline) -> None:
        """Hold `baseline` under `key`; a None key is never held."""
        if key is None:
            return
        with self._lock:
            self._held[key] = baseline
            self._held.move_to_end(key)
            while len(self._held) > _KEPT:
                self._held.popitem(last=False)

    def forget(self) -> None:
        """Drop every kept baseline."""
        with self._lock:
            self._held.clear()


def baseline_key(top: Path, *inputs: object) -> str | None:
    """A digest of the checkout at `top` and of `inputs`, or None when the checkout
    cannot be vouched for.
    """
    digest = hashlib.sha256(repr(inputs).encode("utf-8", "surrogateescape"))
    try:
        for folder, dirs, files in os.walk(top, onerror=_raise):
            dirs.sort()
            for name in sorted([*dirs, *files]):
                if not _add_entry(digest, top, Path(folder) / name):
                    return None
    # `resolve` raises RuntimeError for a link loop before Python 3.13.
    except (OSError, ValueError, RuntimeError):
        return None
    return digest.hexdigest()


def _raise(error: OSError) -> None:
    raise error


def _add_entry(digest: hashlib._Hash, top: Path, path: Path) -> bool:
    """Feed one directory entry to `digest`; False when its contents are out of reach."""
    mode = path.lstat().st_mode
    digest.update(
        f"\0{path.relative_to(top).as_posix()}\0{stat.S_IFMT(mode)}\0".encode(
            "utf-8", "surrogateescape"
        )
    )
    if stat.S_ISLNK(mode):
        # Only a link to a file in the checkout: what it names is hashed there too.
        target = path.resolve()
        digest.update(os.readlink(path).encode("utf-8", "surrogateescape"))
        return target.is_file() and target.is_relative_to(top.resolve())
    if stat.S_ISREG(mode):
        _add_file(digest, path)
        return True
    return stat.S_ISDIR(mode)


def _add_file(digest: hashlib._Hash, path: Path) -> None:
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            size += len(chunk)
            digest.update(chunk)
    digest.update(f"\0{size}".encode())
