"""A cached row describes one read of a file, not two (#1292)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy import index as index_module
from archy.graph import build_graph, discover_modules, graph_to_dict
from archy.index import build_graph_cached, open_index, sync


def _imports(graph: dict, qualname: str) -> list[str]:
    """The external modules `qualname` imports, from the serialized graph."""
    return sorted(e["target"] for e in graph["edges"] if e["source"] == qualname)


def test_a_file_changed_between_hash_and_parse_does_not_stick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file turns `import os` into `import sys` right after it is hashed.

    Hand-worked: the old two-read code stored sha(os) beside the parse of sys.
    Putting `import os` back then made the hash match, so the row was reused and
    the warm graph said `sys` while a cold build said `os`. One read gives the
    hash and the parse of the same bytes, so the restored file matches a row
    that really holds `os`.
    """
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    a = pkg / "a.py"
    a.write_text("import os\n")
    db = tmp_path / "index.db"

    real_sha = index_module._sha256
    raced: list[Path] = []

    def hash_then_edit(source: bytes) -> str:
        digest = real_sha(source)
        if source == b"import os\n":  # not `__init__.py`, which is hashed first
            a.write_text("import sys\n")
            raced.append(a)
        return digest

    monkeypatch.setattr(index_module, "_sha256", hash_then_edit)
    conn = open_index(db)
    sync(conn, discover_modules(tmp_path))
    conn.commit()  # `sync` leaves the transaction to its caller
    conn.close()
    monkeypatch.undo()
    assert raced, "the edit never happened, so this test checks nothing"

    a.write_text("import os\n")
    warm = graph_to_dict(build_graph_cached(tmp_path, db_path=db))
    cold = graph_to_dict(build_graph(tmp_path))

    assert _imports(cold, "pkg.a") == ["os"]
    assert _imports(warm, "pkg.a") == ["os"]
