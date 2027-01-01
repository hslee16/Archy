"""Persistent parse cache backing `build_graph`.

Tree-sitter parsing is ~83% of build cost on a pytorch-scale repo (2,910-module
Django: 3.5s parse vs 0.1s resolve); resolution is cheap and *global* (relative
imports, re-export chains, and alias tables all need the full module set). So
the cache stores the expensive per-file `ParseResult` keyed by `(path, sha256)`
and re-runs the existing global resolution every call. That keeps one resolution
code path, which is what guarantees the cached graph is byte-identical to a cold
`build_graph` (the property the test suite asserts) and sidesteps the
incremental-resolution invalidation hazard entirely.

The DB at `.archy/index.db` is a pure cache: deleting it only costs a cold
reparse, never data. A schema-version bump drops and rebuilds it, and a row
written by a different archy or tree-sitter version is re-parsed.

archy:owns        SyncStats, build_graph_cached, default_db_path, load_cached_parse,
                  open_index, sync
archy:mirrored-by default_db_path -> archy.cli_install, archy.watcher,
                  open_index -> archy.cli_install, archy.watcher,
                  sync -> archy.cli_install, archy.watcher
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from collections.abc import Iterable
from importlib.metadata import version
from pathlib import Path
from typing import NamedTuple

import networkx as nx
from pydantic import BaseModel, ConfigDict, ValidationError

from archy import __version__
from archy.graph_assemble import assemble_graph
from archy.graph_discovery import discover_with_unreadable
from archy.graph_models import DEFAULT_IGNORED_DIRS, Module
from archy.graph_parse import gc_paused, leaf_parse, unread_parse, unreadable_parse
from archy.parse_models import ParseResult
from archy.parser import parse_file_bytes
from archy.source_files import read_source
from archy.state_paths import guard_cache_file

# Bump whenever the persisted `ParseResult` shape changes so stale rows are
# dropped rather than silently deserialized with defaults. v2 added
# `FunctionComplexity.shape_hash` / `size` (duplicate-function detection); old
# v1 rows would validate with empty hashes and yield zero duplicates on a warm
# cache until incidental reparse. v3 added `ParseResult.has_main_guard`: a v2
# row would validate with False and silently drop every guarded script from
# the `@entrypoints` set until the file happened to change. v4 added
# `ImportRef.type_checking`: a v3 row would validate with
# False and report every TYPE_CHECKING-guarded import as a runtime dependency
# until the file happened to change. v5 added `ParseResult.dynamic_imports`: a
# v4 row would validate with none and miss literal `import_module` edges. v6
# added `ParseResult.opaque_imports`, which a v5 row would report as none. v7
# replaces the float mtime key with integer mtime/ctime, a text inode and a parse
# time in ns. v8 drops rows holding a real parse of a `.pyi` or extension leaf,
# which the cold build never reads. v9 added `ImportRef.deferred`: a v8 row would
# validate with False and label every function-level import import-time. v10
# added `ParseResult.bindings` and `star_names`: a v9 row would validate with none and route a
# name `__init__` defines to the same-named submodule.
# v11 adds the optional prefix hint to the persisted opaque import sites. v12: `CallRef` gains
# `type_checking` and more guards set `ImportRef.type_checking` (#1827, #1828); a v11 row would
# make an edge only a type checker follows a runtime one.
# v13: an import's module and names are stored in NFKC (#1840).
# v14: `shape_hash` / `size` leave layout and literal kind out (#1916).
# v15: `ParseResult.certain_bindings` (#1935): a v14 row would validate with none.
# v16: `ParseResult.is_plain` and `has_literal_all` (#1936): a v15 row has neither.
# v17: a star in a subscript no longer hides the imports after it (#1937): a v16 row can lack them.
# v18: an import under the `__main__` guard is `deferred` (#1941): a v17 row says it is not.
SCHEMA_VERSION = 18

# A vacuum rewrites the live rows, so save it for a large cache whose pages are
# mostly free. Below this floor the freelist is cheaper to reuse on later edits.
_VACUUM_MIN_BYTES = 4 * 1024 * 1024

# The file clock and time.time_ns() are different clocks: Linux stamps mtime
# from a coarse clock that can lag a tick, and FAT rounds it down to 2 s. An
# mtime within this margin of the parse start is hashed, not trusted.
RACY_MARGIN_NS = 2 * 10**9

# A parser behaviour fix changes no shape, so no hand bump would catch it (#740).
# Stamped on each row, not once per DB: a server still running the old version
# after an upgrade keeps writing to the same file.
_BUILT_BY = (
    f"archy={__version__} tree-sitter={version('tree-sitter')} "
    f"tree-sitter-python={version('tree-sitter-python')}"
)


class _CacheRow(ParseResult):
    """The persisted form of a `ParseResult`.

    `built_by` sits beside the parse fields, not around them, so an older archy
    reading this row ignores it and still loads the parse, rather than rejecting
    the row as invalid.
    """

    built_by: str


class SyncStats(BaseModel):
    """Per-sync accounting: how many files were re-parsed, reused, or pruned."""

    model_config = ConfigDict(frozen=True)

    reparsed: int = 0
    unchanged: int = 0
    pruned: int = 0

    @property
    def total(self) -> int:
        return self.reparsed + self.unchanged


def default_db_path(root: Path) -> Path:
    """Cache location for a project: `<root>/.archy/index.db` (sibling to baselines)."""
    return root / ".archy" / "index.db"


def open_index(db_path: Path, *, check_same_thread: bool = True) -> sqlite3.Connection:
    """Open (creating if needed) the cache DB, rebuilding it on a schema bump.

    The cache is disposable, so a version mismatch just drops the tables rather
    than running a migration. Callers own the returned connection.

    ``check_same_thread=False`` lets the watcher's background thread reuse one
    connection (the IndexManager serializes all access with a lock, so this is
    safe); the CLI keeps the stdlib default.
    """
    guard_cache_file(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    try:
        schema = _read_version(conn)
        if schema is not None and schema != SCHEMA_VERSION:
            conn.executescript("DROP TABLE IF EXISTS files; DROP TABLE IF EXISTS schema_version;")
            schema = None
        conn.execute(
            "CREATE TABLE IF NOT EXISTS files ("
            "path TEXT PRIMARY KEY, mtime_ns INTEGER, ctime_ns INTEGER, ino TEXT, "
            "size INTEGER, sha256 TEXT, parse_json TEXT, last_parsed_at_ns INTEGER)"
        )
        conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER)")
        if schema is None:
            conn.execute("DELETE FROM schema_version")
            conn.execute("INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,))
        conn.commit()
    except BaseException:
        # A non-SQLite or corrupt file fails on the first read: release the
        # handle so the caller's error path (or `archy index clear`) can act on it.
        conn.close()
        raise
    return conn


def _read_version(conn: sqlite3.Connection) -> int | None:
    try:
        row = conn.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
    except sqlite3.OperationalError:
        return None

    if row is None:
        return None

    try:
        return int(row["version"])
    except (TypeError, ValueError):
        # A malformed version must trigger the schema mismatch rebuild.
        return -1


def _sha256(source: bytes) -> str:
    return hashlib.sha256(source).hexdigest()


_REFRESH_STAT_SQL = (
    "UPDATE files SET mtime_ns = ?, ctime_ns = ?, ino = ?, size = ?, "
    "last_parsed_at_ns = ? WHERE path = ?"
)
_UPSERT_SQL = (
    "INSERT INTO files (path, mtime_ns, ctime_ns, ino, size, sha256, "
    "parse_json, last_parsed_at_ns) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
    "ON CONFLICT(path) DO UPDATE SET "
    "mtime_ns = excluded.mtime_ns, ctime_ns = excluded.ctime_ns, ino = excluded.ino, "
    "size = excluded.size, sha256 = excluded.sha256, "
    "parse_json = excluded.parse_json, last_parsed_at_ns = excluded.last_parsed_at_ns"
)


def _stat_key(stat: os.stat_result) -> tuple[int, int, str, int]:
    """The stat columns a cache row is matched on: mtime_ns, ctime_ns, ino, size.

    The inode is TEXT: SQLite integers are signed 64-bit and an inode can be
    larger (up to 128 bits on Windows ReFS from Python 3.12).
    """
    return stat.st_mtime_ns, stat.st_ctime_ns, str(stat.st_ino), stat.st_size


def _dump_parse(result: ParseResult) -> str:
    return _CacheRow(built_by=_BUILT_BY, **dict(result)).model_dump_json()


def load_cached_parse(parse_json: str) -> ParseResult | None:
    """Deserialize a cached `parse_json`, or `None` if it is unusable.

    A row can become corrupt (interrupted write, disk fault), schema-stale (a
    `ParseResult` change shipped without a `SCHEMA_VERSION` bump) or come from
    another archy or tree-sitter version. The DB is a pure cache, so an unusable
    row is a miss, not a fatal error: returning `None` lets `sync()` fall through
    to a reparse that overwrites it. Mirrors how `history.read()` skips a corrupt
    line rather than crashing.
    """
    try:
        row = _CacheRow.model_validate_json(parse_json)
    except ValidationError:
        return None
    if row.built_by != _BUILT_BY:
        return None
    return ParseResult(**{name: getattr(row, name) for name in ParseResult.model_fields})


class _Probe(NamedTuple):
    """What was observed of a file before any of its content was read."""

    path: Path
    stat_key: tuple[int, int, str, int]
    # Taken before the stat, so before every read the row will describe.
    parsed_at_ns: int


def _probe(path: Path) -> _Probe | None:
    """Stamp and stat `path`, or `None` if it cannot be stat'ed."""
    # Take the boundary before reading: an edit during hashing/parsing must
    # not become older than the timestamp recorded for that read.
    parsed_at_ns = time.time_ns()
    try:
        stat = path.stat()
    except OSError:
        return None
    return _Probe(path, _stat_key(stat), parsed_at_ns)


def _row_stat_key(row: sqlite3.Row) -> tuple[int, int, str, int]:
    return row["mtime_ns"], row["ctime_ns"], row["ino"], row["size"]


def _stat_is_trusted(row: sqlite3.Row, stat_key: tuple[int, int, str, int]) -> bool:
    """Whether `row` matches the stat key and its mtime is not racily clean."""
    if _row_stat_key(row) != stat_key:
        return False
    mtime_ns = stat_key[0]
    return mtime_ns + RACY_MARGIN_NS < row["last_parsed_at_ns"]


def _reuse_by_stat(row: sqlite3.Row | None, probe: _Probe) -> ParseResult | None:
    """The cached parse the stat key alone vouches for, without reading the file."""
    if row is None or not _stat_is_trusted(row, probe.stat_key):
        return None
    # `None` for an unusable row: the caller falls through to a reparse, which
    # overwrites it. Keeps the module's "pure cache" promise intact.
    return load_cached_parse(row["parse_json"])


def _reuse_by_hash(
    conn: sqlite3.Connection, row: sqlite3.Row | None, probe: _Probe, sha: str
) -> ParseResult | None:
    """The cached parse of unchanged content, refreshing the row's stat key."""
    if row is None or row["sha256"] != sha:
        return None
    cached = load_cached_parse(row["parse_json"])
    if cached is not None:
        # Stat changed (e.g. a git checkout touched mtime) but content
        # did not: refresh the stat columns, reuse the cached parse.
        conn.execute(_REFRESH_STAT_SQL, (*probe.stat_key, probe.parsed_at_ns, str(probe.path)))
    return cached


def _reparse(conn: sqlite3.Connection, probe: _Probe, source: bytes, sha: str) -> ParseResult:
    """Parse the bytes that were hashed and write the row that describes both (#1292)."""
    result = parse_file_bytes(source)
    conn.execute(
        _UPSERT_SQL,
        (str(probe.path), *probe.stat_key, sha, _dump_parse(result), probe.parsed_at_ns),
    )
    return result


class _Synced(NamedTuple):
    result: ParseResult
    reused: bool


def _sync_leaf(
    conn: sqlite3.Connection, row: sqlite3.Row | None, probe: _Probe, leaf: ParseResult
) -> _Synced:
    """Keep a row for a stub or extension leaf without reading it (#1293).

    The cold build records a leaf without reading it, so a leaf it cannot read
    (mode 000, or a directory named like an extension) is still a module. Its
    parse never depends on its bytes, so the row is matched on the stat key
    alone and carries no hash. A row the stat key cannot vouch for, or one
    `load_cached_parse` refuses (another archy build), is rewritten so
    `archy index status` does not keep counting it stale.
    """
    if _reuse_by_stat(row, probe) is not None:
        return _Synced(leaf, reused=True)
    conn.execute(
        _UPSERT_SQL,
        (str(probe.path), *probe.stat_key, None, _dump_parse(leaf), probe.parsed_at_ns),
    )
    return _Synced(leaf, reused=False)


def _sync_file(conn: sqlite3.Connection, row: sqlite3.Row | None, probe: _Probe) -> _Synced | None:
    """Reuse or re-parse one file, or `None` if it vanished while being read."""
    leaf = leaf_parse(probe.path)
    if leaf is not None:
        return _sync_leaf(conn, row, probe, leaf)
    cached = _reuse_by_stat(row, probe)
    if cached is not None:
        return _Synced(cached, reused=True)
    try:
        # One read feeds the hash and the parse, so a row cannot pair the hash
        # of one content with the parse of another (#1292).
        source = read_source(probe.path)
    except OSError:
        # Gone after the stat: skip this build, re-parsed next time. Still there
        # but unreadable: flagged, and never cached, so a fixed mode is picked up.
        unreadable = unreadable_parse(probe.path)
        return None if unreadable is None else _Synced(unreadable, reused=False)
    sha = _sha256(source)
    cached = _reuse_by_hash(conn, row, probe, sha)
    if cached is not None:
        return _Synced(cached, reused=True)
    return _Synced(_reparse(conn, probe, source, sha), reused=False)


def _read_rows(conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    rows = conn.execute(
        "SELECT path, mtime_ns, ctime_ns, ino, size, sha256, parse_json, "
        "last_parsed_at_ns FROM files"
    ).fetchall()
    return {row["path"]: row for row in rows}


def _prune(conn: sqlite3.Connection, paths: list[str]) -> None:
    if paths:
        conn.executemany("DELETE FROM files WHERE path = ?", [(p,) for p in paths])


def _storage_sizes(conn: sqlite3.Connection) -> tuple[int, int]:
    """The cache file's nominal size and the bytes on SQLite's freelist."""
    page_size = conn.execute("PRAGMA page_size").fetchone()[0]
    page_count = conn.execute("PRAGMA page_count").fetchone()[0]
    freelist_count = conn.execute("PRAGMA freelist_count").fetchone()[0]
    return page_count * page_size, freelist_count * page_size


def _vacuum_fragmented(conn: sqlite3.Connection) -> bool:
    """Repack a large, mostly free cache, returning whether it was rewritten.

    Every failure is a miss for this sync, never a scan failure: another archy
    process can hold the file, the directory can be read-only, or the disk can
    be full. SQLite's VACUUM is transactional, so an interrupted attempt is
    rolled back. The zero busy timeout keeps a locked cache from adding seconds
    here; a later sync tries again because the freelist is still high.
    """
    try:
        busy_timeout = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])
        try:
            conn.execute("PRAGMA busy_timeout = 0")
            size_bytes, reclaimable_bytes = _storage_sizes(conn)
            if size_bytes < _VACUUM_MIN_BYTES or reclaimable_bytes * 2 <= size_bytes:
                return False
            conn.execute("VACUUM").fetchall()
        finally:
            conn.execute(f"PRAGMA busy_timeout = {busy_timeout}")
    except (OSError, sqlite3.Error):
        return False
    return True


def _skipped_source_parse(module: Module) -> ParseResult | None:
    """The fixed parse of a skipped file, else None; a leaf is left to the cache."""
    if not module.skipped or leaf_parse(module.path) is not None:
        return None
    return unread_parse(module)


def sync(
    conn: sqlite3.Connection, modules: list[Module]
) -> tuple[dict[str, ParseResult], SyncStats]:
    """Bring the cache in line with `modules` and return parse results by qualname.

    A skipped source file is never opened: it gets the unread parse, has no cache
    row, and counts as neither reparsed nor unchanged.

    For each other module: compare nanosecond mtime and ctime, inode and size. Reuse a
    matching row only when its mtime is more than RACY_MARGIN_NS older than the
    row's parse start time; otherwise hash to guard against racily clean stat matches. Reuse the
    row if the hash matches, refreshing its stat key and parse time. Re-parse when neither does,
    or when the row is unusable (see `load_cached_parse`), even if the file is
    unchanged. A stub or extension leaf is matched on the stat key alone and
    never read, as the cold build never reads it. Rows for files no longer in
    `modules` are pruned. After the commit, a large cache whose pages are mostly
    free is vacuumed; a failed vacuum is skipped and never fails the sync.
    The returned dict is keyed by qualname, ready to hand
    straight to `assemble_graph`.
    """
    existing = _read_rows(conn)
    current_paths: set[str] = set()
    results: dict[str, ParseResult] = {}
    reparsed = unchanged = 0

    with gc_paused():
        for module in modules:
            unread = _skipped_source_parse(module)
            if unread is not None:
                # Never opened, and no cache row: its stale one is pruned below.
                results[module.qualname] = unread
                continue
            probe = _probe(module.path)
            if probe is None:
                # The file vanished between discovery and sync (a branch switch, a
                # concurrent edit, or the `archy mcp` watcher rebuilding mid-flight).
                # Skip it; any stale cache row is pruned below since its path never
                # enters current_paths.
                continue
            path = str(module.path)
            current_paths.add(path)
            synced = _sync_file(conn, existing.get(path), probe)
            if synced is None:
                continue
            results[module.qualname] = synced.result
            if synced.reused:
                unchanged += 1
            else:
                reparsed += 1

    stale = [p for p in existing if p not in current_paths]
    _prune(conn, stale)
    conn.commit()
    _vacuum_fragmented(conn)

    return results, SyncStats(reparsed=reparsed, unchanged=unchanged, pruned=len(stale))


def build_graph_cached(
    root: Path,
    *,
    ignored_dirs: Iterable[str] = DEFAULT_IGNORED_DIRS,
    extra_roots: Iterable[str] = (),
    db_path: Path | None = None,
    conn: sqlite3.Connection | None = None,
) -> nx.DiGraph:
    """`build_graph` with a persistent parse cache; identical graph, warm-path fast.

    Pass an open `conn` to reuse a connection (the MCP server does); otherwise a
    connection is opened at `db_path` (default `<root>/.archy/index.db`) and
    closed before returning.
    """
    modules, unreadable = discover_with_unreadable(
        root, ignored_dirs=ignored_dirs, extra_roots=extra_roots
    )
    own_conn = conn is None
    if conn is None:
        conn = open_index(db_path or default_db_path(root))
    try:
        parse_results, _stats = sync(conn, modules)
    finally:
        if own_conn:
            conn.close()
    # A module whose file vanished mid-sync is absent from parse_results;
    # assemble_graph drops such modules, so passing the full list is safe.
    return assemble_graph(root, modules, parse_results, unreadable_dirs=unreadable)
