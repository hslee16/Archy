"""Per-root index manager + debounced filesystem watcher for `archy mcp`.

The MCP server is long-lived and is queried for the same project repeatedly
between edits. :class:`IndexManager` keeps one persistent cache connection per
project root and, when watching is started, a `watchdog` observer that runs the
parse-cache sync in the background on a 2-second debounce so the index is warm
before the next tool call.

The watcher is a *latency optimization* on top of the part-1 cache, never a
correctness mechanism: every `build_graph` still runs a sync under the lock, so
a graph is never stale even if the watcher missed an event or was never started.
That is why a missed event, a watcher that fails to start (no inotify slots,
sandbox), or a crashed debounce thread can only cost a re-sync, never a wrong
answer.

Above the parses, the last assembled graph is kept in memory (#814). Discovery,
the sync and the disk reads of assembly (`AssemblyInputs`) still run on every
call, and the graph is reused only when everything they report is what it was
assembled from. Values
derived from it, such as the score, are kept and dropped with it. Nothing here is
persisted, so another archy version cannot read it. `bench/index_replay.py`
checks it against a cold build across real commits.

Concurrency: one connection guarded by one lock. Both the tool-call thread
(`build_graph` / `sync_now`) and the debounce thread acquire the same lock, so
SQLite is only ever touched by one thread at a time (hence
`check_same_thread=False` is safe).
The debounce timer has a lock of its own, never held during a sync, so a file
event does not wait on a tool call.

archy:owns        IndexManager
"""

from __future__ import annotations

import contextlib
import hashlib
import pickle
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

import networkx as nx

from archy.graph_assemble import assemble_from_inputs, assembly_inputs
from archy.graph_discovery import discover_with_unreadable, is_ignored_path
from archy.graph_models import (
    DEFAULT_IGNORED_DIRS,
    HARD_IGNORED_DIRS,
    Module,
    ScanTooLargeError,
)
from archy.index import SyncStats, default_db_path, open_index, sync
from archy.parse_models import ParseResult

DEBOUNCE_SECONDS = 2.0


class _ObserverLike(Protocol):
    """The slice of watchdog's Observer the manager uses (avoids a hard import)."""

    def is_alive(self) -> bool: ...
    def stop(self) -> None: ...
    def join(self, timeout: float | None = None) -> None: ...


def _parsed_digest(modules: list[Module], results: dict[str, ParseResult]) -> bytes:
    """One hash of the module list and every parse assembly will be given.

    Taken from the parses in memory, not the cache rows, which another process
    can rewrite between the sync and a second read.
    """
    digest = hashlib.sha256()
    for m in modules:
        result = results.get(m.qualname)
        digest.update(repr((m.qualname, str(m.path), m.is_package, m.aliases)).encode())
        if result is not None:
            digest.update(result.model_dump_json().encode())
        digest.update(b"\0")
    return digest.digest()


class _Assembled:
    """The last assembled graph, what it was assembled from, and what came of it.

    The graph is kept pickled: callers strip nodes from the one they get, and
    loading restores node and edge order exactly, which `DiGraph.copy` does not
    for predecessors. The bytes never leave this process.
    """

    def __init__(self, key: object, graph: nx.DiGraph) -> None:
        self.key = key
        self.pickled = pickle.dumps(graph, pickle.HIGHEST_PROTOCOL)
        self.derived: dict[object, object] = {}


class IndexManager:
    """Owns one project's cache connection, freshness, and optional watcher."""

    def __init__(
        self,
        root: Path,
        *,
        ignored_dirs: Iterable[str] = DEFAULT_IGNORED_DIRS,
        extra_roots: Iterable[str] = (),
        db_path: Path | None = None,
        max_modules: int | None = None,
    ) -> None:
        self.root = root
        self._ignored_dirs = frozenset(ignored_dirs)
        self._extra_roots = tuple(extra_roots)
        self.watch_limit = max_modules
        self._conn = open_index(db_path or default_db_path(root), check_same_thread=False)
        self._lock = threading.Lock()
        self._assembled: _Assembled | None = None
        # The debounce has its own lock: a file event must not wait on a tool call.
        self._timer_lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._sync_due = 0.0
        self._stopped = False
        # Refused by the scan on the name alone, wherever they sit.
        self._skipped_names = HARD_IGNORED_DIRS | (self._ignored_dirs - DEFAULT_IGNORED_DIRS)
        self._observer: _ObserverLike | None = None

    # --- graph building (tool-call thread) -------------------------------
    def _sync_locked(
        self, max_modules: int | None
    ) -> tuple[list, dict, SyncStats, tuple[str, ...]]:
        """Discover, sync, and return the unreadable directories discovery already found (#814)."""
        modules, unreadable = discover_with_unreadable(
            self.root,
            ignored_dirs=self._ignored_dirs,
            extra_roots=self._extra_roots,
            max_modules=max_modules,
        )
        results, stats = sync(self._conn, modules)
        return modules, results, stats, unreadable

    def build_graph(self, max_modules: int | None = None) -> nx.DiGraph:
        """The graph of the tree as it is now; the caller's own copy to change."""
        return self.build_with_derived(max_modules=max_modules)[0]

    def build_with_derived(
        self, max_modules: int | None = None
    ) -> tuple[nx.DiGraph, dict[object, object]]:
        """`build_graph`, plus a store for values computed from that same graph.

        The store lives as long as the graph does: a later call over an unchanged
        tree gets the same one, and a change to any input starts an empty one.
        """
        graph, derived, _ = self.build_with_parses(max_modules=max_modules)
        return graph, derived

    def build_with_parses(
        self, max_modules: int | None = None
    ) -> tuple[nx.DiGraph, dict[object, object], tuple[tuple, dict]]:
        """`build_with_derived`, plus the `(modules, parse_results)` the graph was
        assembled from, so a caller that needs both reads the tree once (#1987).
        """
        with self._lock:
            modules, results, _, unreadable = self._sync_locked(max_modules)
            parsed = [m for m in modules if m.qualname in results]
            inputs = assembly_inputs(self.root, parsed, unreadable_dirs=unreadable)
            key = (_parsed_digest(modules, results), inputs)
            scan = (tuple(modules), results)
            held = self._assembled
            if held is not None and held.key == key:
                return pickle.loads(held.pickled), held.derived, scan
            self._assembled = None
            graph = assemble_from_inputs(parsed, results, inputs)
            self._assembled = _Assembled(key, graph)
            return graph, self._assembled.derived, scan

    def parse_map(self, max_modules: int | None = None) -> tuple[list, dict]:
        """Sync the cache and return `(modules, parse_results)` without assembling.

        The function-grained warm path (used by `archy_duplicates`): duplicate
        detection needs the individual `ParseResult.functions` rows that
        `assemble_graph` rolls up into per-module aggregates and discards.
        """
        with self._lock:
            modules, results, _, _ = self._sync_locked(max_modules)
            return modules, results

    def sync_now(self) -> SyncStats:
        """Run a sync without assembling a graph (used by the debounce fire)."""
        with self._lock:
            try:
                _, _, stats, _ = self._sync_locked(self.watch_limit)
            except ScanTooLargeError:
                # The next tool call reports the refusal. Leave the warm index untouched.
                return SyncStats()
            return stats

    @property
    def watching(self) -> bool:
        """Whether the observer runs. No product reader: tests pin eviction with it."""
        observer = self._observer
        return observer is not None and observer.is_alive()

    # --- watcher (background threads) ------------------------------------
    def start_watching(self) -> bool:
        """Start the debounced watcher. Returns False if watchdog is unavailable.

        Best-effort: any failure (missing watchdog, no inotify capacity, a
        sandboxed filesystem) leaves the manager fully functional via on-demand
        sync; the server must still serve.
        """
        if self._observer is not None and self._observer.is_alive():
            return True
        self._observer = None
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except Exception:
            return False

        manager = self

        class _Handler(FileSystemEventHandler):
            def on_any_event(self, event: object) -> None:
                manager._on_fs_event(event)

        try:
            observer = Observer()
            observer.schedule(_Handler(), str(self.root), recursive=True)
            observer.daemon = True
            observer.start()
        except Exception:
            return False
        self._observer = observer
        return True

    def _on_fs_event(self, event: object) -> None:
        if getattr(event, "is_directory", False):
            return
        candidates = [getattr(event, "src_path", "")]
        dest = getattr(event, "dest_path", "")
        if dest:
            candidates.append(dest)
        if any(self._is_watched_py(Path(p)) for p in candidates if p):
            self._note_event()

    def _is_watched_py(self, path: Path) -> bool:
        """A Python source file the scan would also read.

        Shares the scan's own predicate so the watcher and a cold build cannot
        disagree about a directory (#518). Filters out `.archy/index.db` writes
        (not `.py`) so the cache's own writes can't feed the watcher a loop.
        """
        if path.suffix != ".py":
            return False
        if self._under_skipped_name(path):
            return False
        return not is_ignored_path(
            path, self._ignored_dirs, self.root, extra_roots=self._extra_roots
        )

    def _under_skipped_name(self, path: Path) -> bool:
        """Answers for a `.venv` full of events without reading the disk.

        Goes by the path as written, so a link there to a scanned file is refused
        here though not by the scan; the target's own event still arrives.
        """
        if not path.is_relative_to(self.root):
            return False
        return not self._skipped_names.isdisjoint(path.relative_to(self.root).parts[:-1])

    def _note_event(self) -> None:
        """Push the sync back; one timer thread serves a whole burst."""
        with self._timer_lock:
            self._sync_due = time.monotonic() + DEBOUNCE_SECONDS
            if self._timer is None and not self._stopped:
                self._arm(DEBOUNCE_SECONDS)

    def _arm(self, delay: float) -> None:
        """Start the timer. The caller holds `_timer_lock`."""
        timer = threading.Timer(delay, self._debounced_fire)
        timer.daemon = True
        timer.start()
        self._timer = timer

    def _debounced_fire(self) -> None:
        with self._timer_lock:
            self._timer = None
            if self._stopped:
                return
            remaining = self._sync_due - time.monotonic()
            if remaining > 0:
                self._arm(remaining)
                return
        # The watcher must never crash the server; a failed background sync is
        # corrected by the next on-demand build.
        with contextlib.suppress(Exception):
            self.sync_now()

    def stop(self) -> None:
        observer = self._observer
        if observer is not None:
            observer.stop()
            observer.join(timeout=2)
            self._observer = None
        with self._timer_lock:
            self._stopped = True
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        with self._lock:
            self._conn.close()
