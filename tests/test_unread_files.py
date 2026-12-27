"""Files a repository controls are only read when they are ordinary files inside it."""

from __future__ import annotations

import json
import os
import sys
import warnings
from pathlib import Path

import networkx as nx
import pytest
from click.testing import CliRunner

from archy import mcp_runs
from archy.cli import main
from archy.graph import build_graph
from archy.graph_discovery import SkippedFileWarning
from archy.index import build_graph_cached

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs symlinks and FIFOs")

# `to_pipe.py` links to `pipe.py`, so the two are one module under the pipe's name.
_UNREAD = {"pkg/outside.py", "pkg/pipe.py", "pkg/device.py", "pkg/big.py"}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "proj"
    pkg = root / "pkg"
    pkg.mkdir(parents=True)
    (tmp_path / "elsewhere.py").write_text("import secretlib\n")
    (pkg / "__init__.py").write_text("")
    (pkg / "real.py").write_text("import os\n")
    (pkg / "inside.py").symlink_to("real.py")
    (pkg / "uses.py").write_text("import pkg.outside\nimport pkg.pipe\nimport pkg.inside\n")
    (pkg / "outside.py").symlink_to(tmp_path / "elsewhere.py")
    os.mkfifo(pkg / "pipe.py")
    os.mkfifo(tmp_path / "fifo")
    (pkg / "to_pipe.py").symlink_to(tmp_path / "proj" / "pkg" / "pipe.py")
    # Bounded stand-ins would hide a hang; /dev/null is safe to read if the check regresses.
    (pkg / "device.py").symlink_to("/dev/null")
    with (pkg / "big.py").open("wb") as handle:
        handle.truncate(32 * 1024 * 1024 + 1)
    return root


def _build(root: Path, how) -> nx.DiGraph:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        graph = how(root)
    skipped = [str(w.message) for w in caught if issubclass(w.category, SkippedFileWarning)]
    assert len(skipped) == len(_UNREAD)
    return graph


@pytest.mark.parametrize("how", [build_graph, build_graph_cached])
def test_unreadable_kinds_are_named_and_never_read(project: Path, how) -> None:
    _build(project, how)
    # The second build is the warm one for the cache.
    graph = _build(project, how)
    assert set(graph.graph["unparsed_files"]) == _UNREAD
    assert "secretlib" not in graph
    # The link into the project keeps working as another name for its target.
    assert graph.has_edge("pkg.uses", "pkg.real")
    # A skipped file is still a module its importers resolve to.
    assert graph.has_edge("pkg.uses", "pkg.outside")


def test_the_warm_index_drops_the_row_of_a_file_that_became_a_link_out(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "__init__.py").write_text("")
    (root / "m.py").write_text("import first\n")
    assert "first" in build_graph_cached(root)
    (tmp_path / "away.py").write_text("import second\n")
    (root / "m.py").unlink()
    (root / "m.py").symlink_to(tmp_path / "away.py")
    with pytest.warns(SkippedFileWarning):
        graph = build_graph_cached(root)
    assert "first" not in graph and "second" not in graph


def test_cli_text_and_json_and_mcp_name_the_skipped_files(project: Path) -> None:
    text = CliRunner().invoke(main, ["cycles", str(project)])
    assert text.exit_code == 0, text.output
    for name in _UNREAD:
        assert f"did not read '{name}'" in text.stderr
    machine = CliRunner().invoke(main, ["cycles", str(project), "--format", "json"])
    assert set(json.loads(machine.stdout)["unparsed_files"]) == _UNREAD
    scan = mcp_runs.run_cycles(project, internal_only=True, min_size=2)
    assert not isinstance(scan, list)
    payload = scan.model_dump()
    assert set(payload["unparsed_files"]) == _UNREAD


@pytest.mark.parametrize("command", ["health", "conventions", "duplicates"])
def test_commands_that_read_sources_themselves_do_not_block(project: Path, command: str) -> None:
    result = CliRunner().invoke(main, [command, str(project), "--format", "json"])
    assert result.exit_code == 0, result.output
    assert "secretlib" not in result.stdout
    if command != "duplicates":
        for name in _UNREAD:
            assert name in result.stdout


def test_emit_headers_leaves_skipped_files_alone(project: Path) -> None:
    # A public symbol on each side, so a header is there to be written into either.
    source = "def shared() -> None:\n    pass\n"
    outside = project.parent / "elsewhere.py"
    outside.write_text(source)
    (project / "pkg" / "real.py").write_text(source)

    result = CliRunner().invoke(main, ["conventions", str(project), "--emit-headers", "--write"])

    # A skipped file leaves the run unverified, which is exit 1.
    assert result.exit_code == 1, result.output
    assert "archy:owns" in (project / "pkg" / "real.py").read_text()
    assert outside.read_text() == source
