"""What one discovery asks the filesystem more than once, remembered until it ends (#1979).

Nothing is kept between discoveries: the MCP server lives through renamed
directories and retargeted symlinks.

archy:owns        listing, resolve, scan_memo
"""

from __future__ import annotations

import os
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path


class _Memo:
    def __init__(self) -> None:
        self.resolved: dict[Path, Path] = {}
        self.listings: dict[object, list[tuple[str, tuple[str, ...]]]] = {}


_MEMO: ContextVar[_Memo | None] = ContextVar("archy_scan_memo", default=None)


@contextmanager
def scan_memo() -> Generator[None]:
    """Remember resolved directories and listings for the duration of the block."""
    token = _MEMO.set(_Memo())
    try:
        yield
    finally:
        _MEMO.reset(token)


def resolve(path: Path) -> Path:
    """`path.resolve()`, reading each directory's links once inside `scan_memo`.

    For paths a walk produced. A link target the kernel cannot walk through
    (`file/..`) can resolve differently from `Path.resolve`.
    """
    memo = _MEMO.get()
    if memo is None:
        return path.resolve()
    known = memo.resolved.get(path)
    if known is None:
        # Only a link needs following: anything else is its parent's target plus
        # its own name. `..` and relative paths are left to `Path.resolve`.
        alone = path.parent == path or not path.is_absolute() or ".." in path.parts
        if alone or os.path.islink(path):
            known = path.resolve()
        else:
            known = resolve(path.parent) / path.name
        memo.resolved[path] = known
    return known


def listing(
    key: object, walk: Callable[[], list[tuple[str, tuple[str, ...]]]]
) -> list[tuple[str, tuple[str, ...]]]:
    """`walk()`, run once per `key` inside `scan_memo`."""
    memo = _MEMO.get()
    if memo is None:
        return walk()
    if key not in memo.listings:
        memo.listings[key] = walk()
    return memo.listings[key]
