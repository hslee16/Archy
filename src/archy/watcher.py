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

archy:owns        IndexManager
"""

from __future__ import annotations

import contextlib
import hashlib
import pickle
import threading
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

import networkx as nx

from archy.graph_assemble import assemble_from_inputs, assembly_inputs
from archy.graph_discovery import discover_with_unreadable, is_ignored_path
from archy.graph_models import DEFAULT_IGNORED_DIRS, Module, ScanTooLargeError
from archy.index import SyncStats, default_db_path, open_index, sync
from archy.parse_models import ParseResult

DEBOUNCE_SECONDS = 2.0


class _ObserverLike(Protocol):
    """The slice of watchdog's Observer the manager uses (avoids a hard import)."""

    def is_alive(self) -> bool: ...
    def stop(self) -> None: ...
    def join(self, timeout: float | None = None) -> None: ...


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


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
    ) -> None:
        self.root = root
        self._ignored_dirs = frozenset(ignored_dirs)
        self._extra_roots = tuple(extra_roots)
        self._conn = open_index(db_path or default_db_path(root), check_same_thread=False)
        self._lock = threading.Lock()
        self._assembled: _Assembled | None = None
        self.last_synced_at: str | None = None
        self._timer: threading.Timer | None = None
        self._observer: _ObserverLike | None = None

    # --- graph building (tool-call thread) -------------------------------
    def _sync_locked(self) -> tuple[list, dict, SyncStats, tuple[str, ...]]:
        """Discover, sync, and return the unreadable directories discovery already found (#814)."""
        modules, unreadable = discover_with_unreadable(
            self.root, ignored_dirs=self._ignored_dirs, extra_roots=self._extra_roots
        )
        results, stats = sync(self._conn, modules)
        self.last_synced_at = _now()
        return modules, results, stats, unreadable

    def _check_limit(self, modules: list, max_modules: int | None) -> None:
        """Refuse a tree that discovery just found to be over the scan-size guard.

        The guard belongs here as well as at creation (#1252): a project that grows
        past `max_modules` while the server is up has to refuse on the next tool
        call, and this is the one discovery walk a warm call already makes.
        """
        if max_modules is None or max_modules <= 0:
            return
        if len(modules) > max_modules:
            raise ScanTooLargeError(len(modules), self.root, max_modules)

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
        with self._lock:
            modules, results, _, unreadable = self._sync_locked()
            self._check_limit(modules, max_modules)
            parsed = [m for m in modules if m.qualname in results]
            inputs = assembly_inputs(self.root, parsed, unreadable_dirs=unreadable)
            key = (_parsed_digest(modules, results), inputs)
            held = self._assembled
            if held is not None and held.key == key:
                return pickle.loads(held.pickled), held.derived
            self._assembled = None
            graph = assemble_from_inputs(parsed, results, inputs)
            self._assembled = _Assembled(key, graph)
            return graph, self._assembled.derived

    def parse_map(self, max_modules: int | None = None) -> tuple[list, dict]:
        """Sync the cache and return `(modules, parse_results)` without assembling.

        The function-grained warm path (used by `archy_duplicates`): duplicate
        detection needs the individual `ParseResult.functions` rows that
        `assemble_graph` rolls up into per-module aggregates and discards.
        """
        with self._lock:
            modules, results, _, _ = self._sync_locked()
            self._check_limit(modules, max_modules)
            return modules, results

    def sync_now(self) -> SyncStats:
        """Run a sync without assembling a graph (used by the debounce fire)."""
        with self._lock:
            _, _, stats, _ = self._sync_locked()
            return stats

    def cached_file_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM files").fetchone()
            return int(row[0])

    @property
    def watching(self) -> bool:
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
            self._reset_timer()

    def _is_watched_py(self, path: Path) -> bool:
        """A Python source file the scan would also read.

        Shares the scan's own predicate so the watcher and a cold build cannot
        disagree about a directory (#518). Filters out `.archy/index.db` writes
        (not `.py`) so the cache's own writes can't feed the watcher a loop.
        """
        if path.suffix != ".py":
            return False
        return not is_ignored_path(
            path, self._ignored_dirs, self.root, extra_roots=self._extra_roots
        )

    def _reset_timer(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(DEBOUNCE_SECONDS, self._debounced_fire)
            self._timer.daemon = True
            self._timer.start()

    def _debounced_fire(self) -> None:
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
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._conn.close()
