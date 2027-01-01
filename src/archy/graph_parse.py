"""The parse recorded for a module whose source is not read.

Shared by the cold build and the cached index, below both.

archy:owns        gc_paused, leaf_parse, unread_parse, unreadable_parse
archy:mirrored-by gc_paused -> archy.graph, archy.index, leaf_parse -> archy.graph,
                  archy.index, unread_parse -> archy.conventions_collect, archy.graph,
                  archy.index, unreadable_parse -> archy.graph, archy.index
"""

from __future__ import annotations

import gc
import threading
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from archy.graph_discovery import _is_extension_or_stub_leaf
from archy.graph_models import Module
from archy.parse_models import ParseResult

_EMPTY_PARSE = ParseResult(imports=(), has_errors=False)


class _Pause:
    """How many parses are running, and whether the first found the collector on."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running = 0
        self.was_enabled = False


_PAUSE = _Pause()


@contextmanager
def gc_paused() -> Generator[None]:
    """Keep the cyclic collector off while a tree is parsed (#1976).

    A parse keeps hundreds of thousands of small objects and leaves no cyclic
    garbage, so each collection walks the survivors to free nothing. The MCP server
    can parse on two threads at once, so the first in saves the state and the last
    out restores it: a host that runs without the collector keeps it off.
    """
    with _PAUSE.lock:
        if _PAUSE.running == 0:
            _PAUSE.was_enabled = gc.isenabled()
            gc.disable()
        _PAUSE.running += 1
    try:
        yield
    finally:
        with _PAUSE.lock:
            _PAUSE.running -= 1
            if _PAUSE.running == 0 and _PAUSE.was_enabled:
                gc.enable()


def leaf_parse(path: Path) -> ParseResult | None:
    """The parse of a file whose source is never read, else None.

    Compiled extensions are not Python source, and stub-only leaves are recorded
    so imports resolve, with no import graph of their own (#665). Shared with the
    cached path, which once parsed stubs the cold path did not.
    """
    return _EMPTY_PARSE if _is_extension_or_stub_leaf(path) else None


_UNREADABLE_PARSE = ParseResult(imports=(), has_errors=True)


def unread_parse(module: Module) -> ParseResult | None:
    """The fixed parse for a module that is never opened (a leaf or a skipped file), else None.

    A skipped file is flagged like one that did not parse, so every surface that
    lists unparsed files names it.
    """
    leaf = leaf_parse(module.path)
    if leaf is not None or module.skipped is None:
        return leaf
    return _UNREADABLE_PARSE


def unreadable_parse(path: Path) -> ParseResult | None:
    """The parse recorded for a file that raised `OSError` on read, else None.

    A file that still exists but cannot be read (mode 000, a broken mount) is a
    module archy could not parse, so it is flagged like a syntax error: a node
    with no edges, listed under `parse_errors` and warned about, instead of
    vanishing from every result (#800). A file that is gone (a branch switch, a
    concurrent edit, or the `archy mcp` watcher rebuilding mid-flight) returns
    None and is skipped; `assemble_graph` drops modules with no parse result and
    the next build picks it up once disk settles. Shared with the cached path.
    """
    return _UNREADABLE_PARSE if path.exists() else None
