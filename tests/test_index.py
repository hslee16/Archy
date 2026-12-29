"""Tests for the persistent parse cache (`archy.index`).

The load-bearing contract is one invariant: a cache-backed build is byte-identical
to a cold `build_graph` no matter what mutation sequence preceded it. Asserting
`graph_to_dict(cached) == graph_to_dict(cold)` after each mutation covers the
spec's invalidation cases (rename, delete-then-readd, import-target-rename,
circular recompute) without any incremental-resolution logic to get wrong, since
the cached path re-resolves globally every call.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from importlib.metadata import version
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import __version__
from archy import index as index_module
from archy.cli import main
from archy.graph import Module, build_graph, discover_modules, graph_to_dict
from archy.index import (
    SCHEMA_VERSION,
    SyncStats,
    build_graph_cached,
    default_db_path,
    open_index,
    sync,
)
from archy.parser import ParseResult
from archy.source_files import read_source


def _write(root: Path, rel: str, body: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")
    return p


def _inflate_cache(conn: sqlite3.Connection, rows: int, payload_size: int) -> None:
    """Fill the cache with rows no module owns, ready for a sync to prune."""
    payload = "x" * payload_size
    conn.executemany(
        "INSERT INTO files (path, parse_json) VALUES (?, ?)",
        [(f"/gone/{i}.py", payload) for i in range(rows)],
    )


def _page_counts(db: Path) -> tuple[int, int]:
    conn = sqlite3.connect(db)
    try:
        page_count = conn.execute("PRAGMA page_count").fetchone()[0]
        freelist_count = conn.execute("PRAGMA freelist_count").fetchone()[0]
    finally:
        conn.close()
    return page_count, freelist_count


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A small multi-module package with import + relative-import edges."""
    pkg = tmp_path / "pkg"
    _write(pkg, "__init__.py", "")
    _write(pkg, "a.py", "from pkg import b\nfrom pkg.sub import c\n")
    _write(pkg, "b.py", "VALUE = 1\n")
    _write(pkg, "sub/__init__.py", "")
    _write(pkg, "sub/c.py", "from .. import b\n")
    return tmp_path


def _equal(root: Path, db_path: Path) -> bool:
    """Cached build matches a cold build, by canonical serialization."""
    return graph_to_dict(build_graph_cached(root, db_path=db_path)) == graph_to_dict(
        build_graph(root)
    )


def test_cold_cache_matches_cold_build(project: Path, tmp_path: Path):
    """A cold build through the cache. Deliberately NOT the cache's own claim.

    On an empty database `sync` returns the freshly parsed object and no cached
    row is ever read, so both sides of this are the same `parse_file` +
    `assemble_graph` computation and it cannot fail on anything the cache does.
    A write-only cache (storing a corrupt blob so every warm read misses) leaves
    it green (#439). It is kept because the cold path is still worth exercising,
    and renamed expectations live in `test_warm_cache_reads_what_it_wrote` below,
    which is where the cache is actually the thing under test.
    """
    assert _equal(project, tmp_path / "index.db")


def test_warm_cache_reads_what_it_wrote(project: Path, tmp_path: Path):
    """The claim the cold test cannot make: a row written on one build is read
    back on the next and produces the same graph.

    Pins it two ways, because equality alone is satisfied by a cache that
    silently re-parses everything: nothing may be reparsed on the second pass,
    and the graph must still match a cold build.
    """
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)

    modules = discover_modules(project)
    with open_index(db) as conn:
        _, stats = sync(conn, modules)

    assert stats.reparsed == 0, "a warm build must not re-parse an unchanged file"
    # EVERY module, not just one: `> 0` would pass a partial-cache bug that
    # needlessly re-parses some files while still returning the right graph.
    assert stats.unchanged == len(modules)
    assert _equal(project, db)


def test_noop_resync_matches(project: Path, tmp_path: Path):
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)  # populate so this run exercises the all-cached path
    assert _equal(project, db)


def test_edit_file_picked_up(project: Path, tmp_path: Path):
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)
    # A new import edge must survive the cache: the changed file is re-parsed and
    # the global re-resolve picks the edge up.
    _write(project / "pkg", "b.py", "from pkg import a\nVALUE = 2\n")
    assert _equal(project, db)


def test_add_file_picked_up(project: Path, tmp_path: Path):
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)
    _write(project / "pkg", "d.py", "from pkg import b\n")
    assert _equal(project, db)


def test_delete_file_pruned(project: Path, tmp_path: Path):
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)
    (project / "pkg" / "b.py").unlink()
    assert _equal(project, db)


def test_rename_module(project: Path, tmp_path: Path):
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)
    (project / "pkg" / "b.py").rename(project / "pkg" / "renamed.py")
    _write(project / "pkg", "a.py", "from pkg import renamed\nfrom pkg.sub import c\n")
    assert _equal(project, db)


def test_delete_then_readd(project: Path, tmp_path: Path):
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)
    body = (project / "pkg" / "b.py").read_text()
    (project / "pkg" / "b.py").unlink()
    # The intermediate sync must record the absence, so re-adding identical
    # content is not silently served from the pre-deletion cache row.
    build_graph_cached(project, db_path=db)
    _write(project / "pkg", "b.py", body)
    assert _equal(project, db)


def test_import_target_rename(project: Path, tmp_path: Path):
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)
    _write(project / "pkg", "e.py", "X = 1\n")
    _write(project / "pkg", "a.py", "from pkg import e\nfrom pkg.sub import c\n")
    assert _equal(project, db)


def test_circular_imports(tmp_path: Path):
    pkg = tmp_path / "cyc"
    _write(pkg, "__init__.py", "")
    _write(pkg, "x.py", "from cyc import y\n")
    _write(pkg, "y.py", "from cyc import x\n")
    db = tmp_path / "index.db"
    build_graph_cached(tmp_path, db_path=db)
    # Break and reform the cycle; cached must still match cold each time.
    _write(pkg, "y.py", "VALUE = 1\n")
    assert _equal(tmp_path, db)
    _write(pkg, "y.py", "from cyc import x\n")
    assert _equal(tmp_path, db)


def test_deleting_db_is_safe(project: Path, tmp_path: Path):
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)
    # An external deletion of the cache must not break a build: it cold-rebuilds.
    db.unlink()
    assert _equal(project, db)


# --- sync accounting -------------------------------------------------------


def test_sync_stats_reparse_then_reuse(project: Path, tmp_path: Path):
    conn = open_index(tmp_path / "index.db")
    modules = discover_modules(project)
    _, first = sync(conn, modules)
    assert first.reparsed == len(modules)
    assert first.unchanged == 0
    _, second = sync(conn, discover_modules(project))
    assert second.reparsed == 0
    assert second.unchanged == len(modules)
    conn.close()


def test_sync_reparses_only_changed(project: Path, tmp_path: Path):
    conn = open_index(tmp_path / "index.db")
    sync(conn, discover_modules(project))
    _write(project / "pkg", "b.py", "VALUE = 99\n")
    _, stats = sync(conn, discover_modules(project))
    assert stats.reparsed == 1
    assert stats.unchanged == len(discover_modules(project)) - 1


def test_sync_prunes_deleted(project: Path, tmp_path: Path):
    conn = open_index(tmp_path / "index.db")
    sync(conn, discover_modules(project))
    (project / "pkg" / "b.py").unlink()
    _, stats = sync(conn, discover_modules(project))
    assert stats.pruned == 1
    conn.close()


def test_sync_vacuums_a_fragmented_cache(tmp_path: Path):
    db = tmp_path / "index.db"
    conn = open_index(db)
    rows = 1600
    _inflate_cache(conn, rows, 3000)
    conn.commit()
    before = db.stat().st_size
    assert before >= 4 * 1024 * 1024, "the fixture must cross the vacuum size floor"

    _, stats = sync(conn, [])

    after = db.stat().st_size
    page_count, freelist_count = _page_counts(db)
    assert stats.pruned == rows
    assert after < before // 2
    assert freelist_count * 10 < page_count
    conn.close()


def test_sync_leaves_a_small_fragmented_cache_alone(tmp_path: Path):
    db = tmp_path / "index.db"
    conn = open_index(db)
    rows = 350
    _inflate_cache(conn, rows, 2000)
    conn.commit()
    before = db.stat().st_size
    assert before < 4 * 1024 * 1024, "the fixture must stay below the vacuum size floor"

    _, stats = sync(conn, [])

    page_count, freelist_count = _page_counts(db)
    assert stats.pruned == rows
    assert db.stat().st_size == before
    assert 0 < freelist_count < page_count
    conn.close()


def test_vacuum_skips_a_locked_cache(tmp_path: Path):
    db = tmp_path / "index.db"
    conn = open_index(db)
    _inflate_cache(conn, 1600, 3000)
    conn.execute("DELETE FROM files")
    conn.commit()
    before = db.stat().st_size
    holder = sqlite3.connect(db)
    try:
        holder.execute("BEGIN")
        holder.execute("SELECT count(*) FROM schema_version").fetchone()
        started = time.monotonic()
        assert index_module._vacuum_fragmented(conn) is False
        assert time.monotonic() - started < 4.0, "a locked cache skips the default busy wait"
        assert db.stat().st_size == before
    finally:
        holder.rollback()
        holder.close()

    assert index_module._vacuum_fragmented(conn) is True
    assert db.stat().st_size < before // 2
    conn.close()


def test_a_failed_vacuum_does_not_fail_sync_and_retries_when_empty(tmp_path: Path, monkeypatch):
    db = tmp_path / "index.db"
    attempts = []
    connect = sqlite3.connect

    class FailFirstVacuum(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if sql.lstrip().upper().startswith("VACUUM"):
                attempts.append(sql)
                if len(attempts) == 1:
                    raise sqlite3.OperationalError("database is locked")
            return super().execute(sql, *args, **kwargs)

    def connect_fail_first(*args, **kwargs):
        kwargs["factory"] = FailFirstVacuum
        return connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect_fail_first)
    conn = open_index(db)
    rows = 1600
    _inflate_cache(conn, rows, 3000)
    conn.commit()
    before = db.stat().st_size

    _, first = sync(conn, [])

    assert first.pruned == rows
    assert db.stat().st_size == before

    _, second = sync(conn, [])

    assert second.pruned == 0
    assert db.stat().st_size < before // 2
    assert len(attempts) == 2
    conn.close()


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="needs chmod to bite",
)
def test_vacuum_failure_on_a_read_only_cache_is_skipped(tmp_path: Path):
    db = tmp_path / "index.db"
    conn = open_index(db)
    _inflate_cache(conn, 1600, 3000)
    conn.execute("DELETE FROM files")
    conn.commit()
    before = db.stat().st_size
    db.chmod(0o444)
    tmp_path.chmod(0o555)
    try:
        assert index_module._vacuum_fragmented(conn) is False
    finally:
        tmp_path.chmod(0o755)
        db.chmod(0o644)
    assert db.stat().st_size == before
    conn.close()


def test_index_status_reports_cache_size(tmp_path: Path):
    _write(tmp_path, "pkg/__init__.py", "")
    runner = CliRunner()
    assert runner.invoke(main, ["index", "sync", str(tmp_path)]).exit_code == 0
    db = default_db_path(tmp_path)

    result = runner.invoke(main, ["index", "status", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert f"size_bytes: {db.stat().st_size}\n" in result.output


def test_touch_without_content_change_is_unchanged(project: Path, tmp_path: Path):
    conn = open_index(tmp_path / "index.db")
    sync(conn, discover_modules(project))
    # Rewrite identical bytes so size matches but mtime advances.
    b = project / "pkg" / "b.py"
    content = b.read_text()
    future = time.time() + 10
    os.utime(b, (future, future))
    b.write_text(content, encoding="utf-8")
    os.utime(b, (future, future))
    _, stats = sync(conn, discover_modules(project))
    # mtime moved so it is re-hashed, but the sha matches -> reused, not reparsed.
    assert stats.reparsed == 0
    assert stats.unchanged == len(discover_modules(project))
    conn.close()


def test_sync_reparses_same_size_edit_with_restored_mtime(tmp_path: Path):
    """#744: pin whole seconds so restoring mtime works on coarse filesystems."""
    path = _write(tmp_path, "a.py", "import b\n")
    timestamp = 1_700_000_000 * 10**9
    os.utime(path, ns=(timestamp, timestamp))
    before = path.stat()
    modules = [Module(qualname="a", path=path, is_package=False)]
    with open_index(tmp_path / "index.db") as conn:
        results, first = sync(conn, modules)
        assert first.reparsed == 1
        assert results["a"].imports[0].module == "b"

        path.write_text("import c\n", encoding="utf-8")
        os.utime(path, ns=(timestamp, timestamp))
        after = path.stat()
        assert after.st_size == before.st_size
        assert after.st_mtime_ns == before.st_mtime_ns == timestamp

        results, second = sync(conn, modules)
        assert results["a"].imports[0].module == "c"
        assert (second.reparsed, second.unchanged) == (1, 0)


def test_cached_graph_picks_up_restored_mtime(tmp_path: Path):
    pkg = tmp_path / "pkg"
    _write(pkg, "__init__.py", "")
    _write(pkg, "b.py", "X = 1\n")
    _write(pkg, "c.py", "X = 1\n")
    path = _write(pkg, "a.py", "from pkg import b\n")
    timestamp = 1_700_000_000 * 10**9
    os.utime(path, ns=(timestamp, timestamp))
    before = path.stat()
    db = tmp_path / "index.db"
    assert build_graph_cached(tmp_path, db_path=db).has_edge("pkg.a", "pkg.b")

    path.write_text("from pkg import c\n", encoding="utf-8")
    os.utime(path, ns=(timestamp, timestamp))
    after = path.stat()
    assert after.st_size == before.st_size
    assert after.st_mtime_ns == before.st_mtime_ns == timestamp

    graph = build_graph_cached(tmp_path, db_path=db)
    assert graph.has_edge("pkg.a", "pkg.c")
    assert not graph.has_edge("pkg.a", "pkg.b")


def test_old_unchanged_file_uses_stat_shortcut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = _write(tmp_path, "a.py", "import b\n")
    timestamp = 1_700_000_000 * 10**9
    os.utime(path, ns=(timestamp, timestamp))
    modules = [Module(qualname="a", path=path, is_package=False)]
    with open_index(tmp_path / "index.db") as conn:
        sync(conn, modules)
        row = conn.execute("SELECT last_parsed_at_ns FROM files").fetchone()
        assert path.stat().st_mtime_ns < row["last_parsed_at_ns"]

        def unexpected_hash(source: bytes) -> str:
            pytest.fail("an old unchanged file should reuse its stat key without hashing")

        monkeypatch.setattr(index_module, "_sha256", unexpected_hash)
        results, stats = sync(conn, modules)
        assert results["a"].imports[0].module == "b"
        assert (stats.reparsed, stats.unchanged) == (0, 1)


@pytest.mark.parametrize("offset", [0, 1], ids=["equal", "newer"])
def test_racy_stat_match_is_hashed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offset: int):
    """A matching stat key is insufficient at or after the row's parse time."""
    path = _write(tmp_path, "a.py", "import b\n")
    timestamp = 1_700_000_000 * 10**9
    os.utime(path, ns=(timestamp, timestamp))
    monkeypatch.setattr(index_module.time, "time_ns", lambda: timestamp - offset)
    modules = [Module(qualname="a", path=path, is_package=False)]
    with open_index(tmp_path / "index.db") as conn:
        sync(conn, modules)
        real_hash = index_module._sha256
        hashed = []

        def record_hash(source: bytes) -> str:
            hashed.append(source)
            return real_hash(source)

        monkeypatch.setattr(index_module, "_sha256", record_hash)
        results, stats = sync(conn, modules)
        assert hashed == [path.read_bytes()]
        assert results["a"].imports[0].module == "b"
        assert (stats.reparsed, stats.unchanged) == (0, 1)


@pytest.mark.parametrize("column", ["mtime_ns", "ctime_ns", "ino", "size"])
def test_stat_key_mismatch_hash_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, column: str
):
    """Each stat field independently forces hashing and is refreshed on a hash hit."""
    path = _write(tmp_path, "a.py", "import b\n")
    timestamp = 1_700_000_000 * 10**9
    os.utime(path, ns=(timestamp, timestamp))
    modules = [Module(qualname="a", path=path, is_package=False)]
    with open_index(tmp_path / "index.db") as conn:
        sync(conn, modules)
        conn.execute(f"UPDATE files SET {column} = {column} - 1")
        real_hash = index_module._sha256
        hashed = []

        def record_hash(source: bytes) -> str:
            hashed.append(source)
            return real_hash(source)

        monkeypatch.setattr(index_module, "_sha256", record_hash)
        _, stats = sync(conn, modules)
        assert hashed == [path.read_bytes()]
        assert (stats.reparsed, stats.unchanged) == (0, 1)
        row = conn.execute("SELECT mtime_ns, ctime_ns, ino, size FROM files").fetchone()
        stat = path.stat()
        assert tuple(row) == (stat.st_mtime_ns, stat.st_ctime_ns, str(stat.st_ino), stat.st_size)
        sync(conn, modules)
        assert hashed == [path.read_bytes()], "the refreshed stat key should now take the shortcut"


def test_touched_file_regains_stat_shortcut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A hash hit after a touch refreshes the parse time, so later syncs skip the hash."""
    path = _write(tmp_path, "a.py", "import b\n")
    timestamp = 1_700_000_000 * 10**9
    os.utime(path, ns=(timestamp, timestamp))
    modules = [Module(qualname="a", path=path, is_package=False)]
    with open_index(tmp_path / "index.db") as conn:
        sync(conn, modules)
        touched = timestamp + 10 * 10**9
        os.utime(path, ns=(touched, touched))
        monkeypatch.setattr(index_module.time, "time_ns", lambda: touched + 3 * 10**9)
        real_hash = index_module._sha256
        hashed = []

        def record_hash(source: bytes) -> str:
            hashed.append(source)
            return real_hash(source)

        monkeypatch.setattr(index_module, "_sha256", record_hash)
        for _ in range(3):
            _, stats = sync(conn, modules)
            assert (stats.reparsed, stats.unchanged) == (0, 1)
        assert hashed == [path.read_bytes()]


def test_mtime_inside_racy_margin_is_hashed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A coarse file clock can stamp an edit before the parse start; the margin covers it."""
    path = _write(tmp_path, "a.py", "import b\n")
    timestamp = 1_700_000_000 * 10**9
    os.utime(path, ns=(timestamp, timestamp))
    parse_start = timestamp + index_module.RACY_MARGIN_NS
    monkeypatch.setattr(index_module.time, "time_ns", lambda: parse_start)
    modules = [Module(qualname="a", path=path, is_package=False)]
    with open_index(tmp_path / "index.db") as conn:
        sync(conn, modules)
        real_hash = index_module._sha256
        hashed = []

        def record_hash(source: bytes) -> str:
            hashed.append(source)
            return real_hash(source)

        monkeypatch.setattr(index_module, "_sha256", record_hash)
        sync(conn, modules)
        assert hashed == [path.read_bytes()]


@pytest.mark.parametrize("ino", [2**63 - 1, 2**63, 2**64 + 5], ids=["max", "over", "wide"])
def test_inode_beyond_sqlite_integer_is_stored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ino: int
):
    """An inode past SQLite's signed 64-bit range must not crash the sync."""
    path = _write(tmp_path, "a.py", "import b\n")
    real_stat = Path.stat

    def wide_stat(self: Path, *args, **kwargs):
        st = real_stat(self, *args, **kwargs)
        if self != path:
            return st
        fields = list(st)
        fields[1] = ino
        return os.stat_result(
            fields, {"st_mtime_ns": st.st_mtime_ns, "st_ctime_ns": st.st_ctime_ns}
        )

    monkeypatch.setattr(Path, "stat", wide_stat)
    modules = [Module(qualname="a", path=path, is_package=False)]
    with open_index(tmp_path / "index.db") as conn:
        results, _ = sync(conn, modules)
        assert results["a"].imports[0].module == "b"
        assert conn.execute("SELECT ino FROM files").fetchone()[0] == str(ino)


def test_status_detects_restored_mtime(tmp_path: Path):
    _write(tmp_path, "pkg/__init__.py", "")
    path = _write(tmp_path, "pkg/a.py", "import b\n")
    timestamp = 1_700_000_000 * 10**9
    os.utime(path, ns=(timestamp, timestamp))
    build_graph_cached(tmp_path)
    result = CliRunner().invoke(main, ["index", "status", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "stale: 0\n" in result.output

    path.write_text("import c\n", encoding="utf-8")
    os.utime(path, ns=(timestamp, timestamp))
    result = CliRunner().invoke(main, ["index", "status", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "stale: 1\n" in result.output


def test_status_marks_racy_stat_match_for_verification(tmp_path: Path):
    _write(tmp_path, "pkg/__init__.py", "")
    path = _write(tmp_path, "pkg/a.py", "import b\n")
    db = default_db_path(tmp_path)
    build_graph_cached(tmp_path, db_path=db)
    with open_index(db) as conn:
        conn.execute("UPDATE files SET last_parsed_at_ns = mtime_ns WHERE path = ?", (str(path),))

    result = CliRunner().invoke(main, ["index", "status", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "stale: 1\n" in result.output


# --- schema versioning -----------------------------------------------------


def test_warm_cache_keeps_the_main_guard(project: Path, tmp_path: Path):
    """`has_main_guard` lives only in the cached `ParseResult`, and
    `graph_to_dict` does not carry the derived set, so `_equal` cannot see it
    go missing. A warm read that dropped it would silently empty `@entrypoints`.
    """
    _write(project, "pkg/run.py", 'if __name__ == "__main__":\n    pass\n')
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)

    warm = build_graph_cached(project, db_path=db)

    assert warm.graph["entrypoints"] == build_graph(project).graph["entrypoints"]
    assert "pkg.run" in warm.graph["entrypoints"]


def test_schema_bump_rebuilds(project: Path, tmp_path: Path):
    db = tmp_path / "index.db"
    conn = open_index(db)
    sync(conn, discover_modules(project))
    conn.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION + 1,))
    conn.commit()
    conn.close()
    # Reopening sees a stale version, drops + recreates; build still matches cold.
    assert _equal(project, db)


@pytest.mark.parametrize("version", [None, "abc"])
def test_open_index_rebuilds_invalid_schema_version(tmp_path: Path, version):
    db = tmp_path / "index.db"
    conn = open_index(db)
    try:
        conn.execute("INSERT INTO files (path) VALUES (?)", ("stale.py",))
        conn.execute("UPDATE schema_version SET version = ?", (version,))
        conn.commit()
    finally:
        conn.close()

    conn = open_index(db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
        assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == SCHEMA_VERSION
    finally:
        conn.close()


def test_schema_six_rebuilds_stat_columns(tmp_path: Path):
    db = tmp_path / "index.db"
    with sqlite3.connect(db) as conn:
        conn.executescript(
            "CREATE TABLE schema_version (version INTEGER);"
            "INSERT INTO schema_version VALUES (6);"
            "CREATE TABLE files (path TEXT PRIMARY KEY, mtime REAL, size INTEGER, "
            "sha256 TEXT, parse_json TEXT, last_parsed_at TEXT);"
            "INSERT INTO files (path) VALUES ('old.py');"
        )
    with open_index(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
        assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == SCHEMA_VERSION
        columns = {row["name"]: row["type"] for row in conn.execute("PRAGMA table_info(files)")}
        for column in ("mtime_ns", "ctime_ns", "last_parsed_at_ns"):
            assert columns[column] == "INTEGER"
        assert columns["ino"] == "TEXT"


def test_default_db_path():
    assert default_db_path(Path("/proj")) == Path("/proj/.archy/index.db")


def test_parse_json_is_valid_json(project: Path, tmp_path: Path):
    conn = open_index(tmp_path / "index.db")
    sync(conn, discover_modules(project))
    row = conn.execute("SELECT parse_json FROM files LIMIT 1").fetchone()
    # A truncated or non-JSON blob would silently break every later cache read,
    # so assert what we stored is parseable.
    json.loads(row["parse_json"])
    conn.close()


@pytest.mark.parametrize(
    "corrupt_json",
    [
        '{"imports": [trunc',  # truncated / non-JSON (interrupted write, disk fault)
        '{"imports":[],"calls":[],"functions":[]}',  # old schema, missing required field
    ],
    ids=["truncated", "schema-stale"],
)
def test_corrupt_cache_row_self_heals(project: Path, tmp_path: Path, corrupt_json: str):
    """Regression for #167: a corrupt/schema-stale parse_json whose mtime+size
    still match disk must NOT crash the build. The docstring promises a pure
    cache; an unusable row is a miss that triggers a reparse, not a fatal
    ValidationError that takes down every graph-building tool until the user
    deletes .archy/index.db by hand."""
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)  # cold build populates the cache

    conn = open_index(db)
    # Corrupt one row's parse_json, leaving mtime/size intact so sync() takes
    # the cheap cache-hit branch and would deserialize the bad blob.
    path = conn.execute("SELECT path FROM files LIMIT 1").fetchone()["path"]
    conn.execute("UPDATE files SET parse_json = ? WHERE path = ?", (corrupt_json, path))
    conn.commit()
    conn.close()

    # Must recover (reparse), matching a cold build, rather than raising.
    assert _equal(project, db)

    # And the corrupt row must be healed in place, not left to crash next time.
    conn = open_index(db)
    healed = conn.execute("SELECT parse_json FROM files WHERE path = ?", (path,)).fetchone()
    conn.close()
    assert healed["parse_json"] != corrupt_json
    ParseResult.model_validate_json(healed["parse_json"])


def test_sync_skips_file_that_vanishes_after_discovery(project: Path, tmp_path: Path):
    """A module listed by discovery can be gone by the time sync stats it
    (branch switch, concurrent edit, watcher mid-rebuild). sync must skip it,
    not crash on the stat()."""
    modules = discover_modules(project)
    next(m for m in modules if m.qualname == "pkg.b").path.unlink()
    conn = open_index(tmp_path / "index.db")
    results, _stats = sync(conn, modules)  # must not raise
    conn.close()
    assert "pkg.b" not in results
    assert "pkg.a" in results


def test_build_graph_cached_survives_vanished_file(project: Path, tmp_path: Path, monkeypatch):
    """If a file vanishes after the stat but before it is read, sync drops it; the
    cached build must keep assemble_graph's module list aligned with the parse
    results so it does not KeyError on the dropped module."""
    real_read = read_source

    def flaky_read(self: Path) -> bytes:
        if self.name == "b.py":
            self.unlink()  # really gone: a file that still exists is reported (#800)
            raise FileNotFoundError(self)
        return real_read(self)

    monkeypatch.setattr("archy.index.read_source", flaky_read)

    g = build_graph_cached(project, db_path=tmp_path / "index.db")  # must not raise

    internal = {n for n, d in g.nodes(data=True) if not d.get("external")}
    assert "pkg.b" not in internal
    assert "pkg.a" in internal


def _resync(project: Path, db: Path) -> SyncStats:
    conn = open_index(db)
    _results, stats = sync(conn, discover_modules(project))
    conn.close()
    return stats


def _forge_a_without_imports(db: Path, **overrides: object) -> None:
    """Rewrite `pkg/a.py`'s row to a wrong parse, keeping its stat and sha256.

    Only a re-parse can bring the imports back. An override of `None` drops the key.
    """
    conn = open_index(db)
    row = conn.execute("SELECT path, parse_json FROM files WHERE path LIKE '%a.py'").fetchone()
    payload = {**json.loads(row["parse_json"]), "imports": [], **overrides}
    payload = {key: value for key, value in payload.items() if value is not None}
    conn.execute(
        "UPDATE files SET parse_json = ? WHERE path = ?", (json.dumps(payload), row["path"])
    )
    conn.commit()
    conn.close()


def test_row_from_this_build_is_served(project: Path, tmp_path: Path):
    """Control for the test below: the forged row reaches the graph."""
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)
    _forge_a_without_imports(db)

    assert not build_graph_cached(project, db_path=db).has_edge("pkg.a", "pkg.b")


@pytest.mark.parametrize(
    "built_by",
    ["archy=0.0.1 tree-sitter=0.1 tree-sitter-python=0.1", None],
    ids=["another-build", "unstamped-as-archy-0.56-wrote-it"],
)
def test_row_from_another_build_is_reparsed(project: Path, tmp_path: Path, built_by: str | None):
    """#740: a parser fix must reach a file an older archy already cached."""
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)
    _forge_a_without_imports(db, built_by=built_by)

    stats = _resync(project, db)

    # Five modules in the fixture; only the forged row is from elsewhere.
    assert (stats.reparsed, stats.unchanged) == (1, 4)
    assert build_graph_cached(project, db_path=db).has_edge("pkg.a", "pkg.b")


def test_a_new_archy_version_reparses_everything(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)
    monkeypatch.setattr("archy.index._BUILT_BY", "archy=999")

    stats = _resync(project, db)

    assert (stats.reparsed, stats.unchanged) == (5, 0)


def test_build_stamp_names_archy_and_the_grammar():
    for package in ("tree-sitter", "tree-sitter-python"):
        assert f"{package}={version(package)}" in index_module._BUILT_BY
    assert f"archy={__version__} " in index_module._BUILT_BY


def test_status_counts_rows_from_another_build_as_stale(project: Path):
    db = default_db_path(project)
    build_graph_cached(project, db_path=db)
    assert "stale: 0\n" in CliRunner().invoke(main, ["index", "status", str(project)]).output
    _forge_a_without_imports(db, built_by="archy=0.0.1")

    result = CliRunner().invoke(main, ["index", "status", str(project)])

    assert result.exit_code == 0, result.output
    assert "stale: 1\n" in result.output
