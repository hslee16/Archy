"""Tests for cache vacuuming and size reporting."""

import os
import sqlite3
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import index as index_module
from archy.cli import main
from archy.index import default_db_path, open_index, sync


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
