"""Whether the tree being scanned is a one-off checkout of a git ref (`diff --since`).

A context variable, not a swap of the warning filters, which are process-wide.

archy:owns        current_ref, is_scanning_ref, scanning_ref
archy:mirrored-by is_scanning_ref -> archy.graph, archy.mcp_runs_core,
                  scanning_ref -> archy.diff_since, archy.graph
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

_scanned_ref: ContextVar[str | None] = ContextVar("archy_scanned_ref", default=None)


@contextmanager
def scanning_ref(ref: str) -> Generator[None]:
    """Say `at REF` in scan warnings: a file broken there may be fine on disk now."""
    token = _scanned_ref.set(ref)
    try:
        yield
    finally:
        _scanned_ref.reset(token)


def is_scanning_ref() -> bool:
    """True inside `scanning_ref`: the tree being read is a one-off checkout of a git ref."""
    return _scanned_ref.get() is not None


def current_ref() -> str | None:
    """The ref being scanned, or None when the tree is the working directory."""
    return _scanned_ref.get()
