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
from archy.layers import LayerConfigError, discover_config, load_config
from archy.smell_diff import collect_smells
from archy.source_files import RefusedFileError, read_source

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


@pytest.mark.parametrize("how", [build_graph, build_graph_cached, build_graph_cached])
def test_unreadable_kinds_are_named_and_never_read(project: Path, how) -> None:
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
    result = CliRunner().invoke(main, ["conventions", str(project), "--emit-headers", "--write"])
    assert result.exception is None or isinstance(result.exception, SystemExit), result.output
    assert (project.parent / "elsewhere.py").read_text() == "import secretlib\n"


def test_smells_are_not_measured_in_a_file_outside_the_project(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (tmp_path / "away.py").write_text("def f(a, b, c, d, e, g):\n    pass\n")
    (root / "m.py").symlink_to(tmp_path / "away.py")
    inventory = collect_smells(root)
    assert inventory.records == ()
    assert [s.path for s in inventory.skipped] == ["m.py"]


def test_read_source_refuses_on_the_open_file(tmp_path: Path, monkeypatch) -> None:
    """A pipe swapped in after the first check is still refused without blocking."""
    pipe = tmp_path / "p"
    os.mkfifo(pipe)
    monkeypatch.setattr("archy.source_files.refusal", lambda *a, **k: None)
    with pytest.raises(RefusedFileError, match="not a regular file"):
        read_source(pipe)


def test_an_oversized_pyproject_is_not_read(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "m.py").write_text("def f(): pass\n")
    scripts = '[project.scripts]\nz = "pkg.m:f"\n'
    (tmp_path / "pyproject.toml").write_text(scripts)
    assert "pkg.m" in build_graph(tmp_path).graph["entrypoints"]
    (tmp_path / "pyproject.toml").write_text(scripts + "#" + "x" * (32 * 1024 * 1024))
    assert "pkg.m" not in build_graph(tmp_path).graph["entrypoints"]


def test_brief_keeps_going_past_a_refused_config(tmp_path: Path) -> None:
    (tmp_path / "__init__.py").write_text("")
    (tmp_path / "archy.yaml").symlink_to("/dev/null")
    payload = mcp_runs.run_brief(tmp_path, with_contracts=False, include_tests=False, top_n=5)
    assert "refusing to read" in (payload.coverage_error or "")


@pytest.mark.parametrize("target", ["pipe", "/dev/null", "outside", "big"])
def test_a_found_config_must_be_an_ordinary_file_of_the_project(
    tmp_path: Path, target: str
) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    (tmp_path / "other.yaml").write_text("layers: {}\n")
    config = root / "archy.yaml"
    if target == "pipe":
        os.mkfifo(config)
    elif target == "/dev/null":
        config.symlink_to(target)
    elif target == "outside":
        config.symlink_to(tmp_path / "other.yaml")
    else:
        config.write_text("#" * (1024 * 1024 + 1))
    with pytest.raises(LayerConfigError, match="refusing to read"):
        discover_config(root)
    result = CliRunner().invoke(main, ["check", str(root)])
    assert result.exit_code == 2, result.output
    assert "refusing to read" in result.stderr


def test_a_found_config_may_link_within_its_repository(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "shared.yaml").write_text("layers: {}\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "archy.yaml").symlink_to("../shared.yaml")
    found = discover_config(tmp_path / "sub")
    assert found == (tmp_path / "sub" / "archy.yaml").parent.resolve() / "archy.yaml"
    assert found is not None and load_config(found).layers == ()


def test_a_named_config_is_capped_and_may_live_anywhere(tmp_path: Path) -> None:
    (tmp_path / "far.yaml").write_text("layers: {}\n")
    (tmp_path / "link.yaml").symlink_to(tmp_path / "far.yaml")
    assert load_config(tmp_path / "link.yaml").layers == ()
    (tmp_path / "huge.yaml").write_text("#" * (1024 * 1024 + 1))
    with pytest.raises(LayerConfigError, match="larger than"):
        load_config(tmp_path / "huge.yaml")


@pytest.mark.parametrize(
    "body",
    [
        "SENTINEL one two\nkey: value\n",
        "a: [SENTINEL\n",
        "a: !!bool SENTINEL\n",
        "a: 'SENTINEL\n",
    ],
)
def test_a_yaml_error_gives_the_place_and_not_the_line(tmp_path: Path, body: str) -> None:
    config = tmp_path / "x.yaml"
    config.write_text(body)
    with pytest.raises(LayerConfigError, match="could not parse YAML") as caught:
        load_config(config)
    assert "SENTINEL" not in str(caught.value)
