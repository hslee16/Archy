"""The server's cache above the parse layer: reused when nothing moved, never when it did (#814).

Every input case asserts two things: that the next call did the work again, and
that its answer equals a cold build's. The second alone would pass with no cache
at all, and the first alone with a cache that rebuilt the wrong graph.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import networkx as nx
import pytest

from archy import mcp_runs_core, watcher
from archy.graph import build_graph, graph_to_dict, internal_subgraph
from archy.index import build_graph_cached
from archy.mcp_runs import run_score
from archy.scan_config import graph_kwargs
from archy.score import compute_score


def _write(root: Path, rel: str, body: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A cycle, a call, an external import and a leaf, so a score has something to say."""
    root = tmp_path / "proj"
    _write(root, "pkg/__init__.py", "")
    _write(root, "pkg/a.py", "import os\nfrom pkg import b\n\ndef f():\n    return b.g()\n")
    _write(root, "pkg/b.py", "from pkg import a\n\ndef g():\n    return 1\n")
    _write(root, "pkg/c.py", "from pkg import a\n")
    return root.resolve()


class _Work:
    """How often assembly and scoring actually ran."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.assembled = self.scored = 0
        assemble, score = watcher.assemble_graph, mcp_runs_core.compute_score

        def assembling(*args, **kwargs):
            self.assembled += 1
            return assemble(*args, **kwargs)

        def scoring(*args, **kwargs):
            self.scored += 1
            return score(*args, **kwargs)

        monkeypatch.setattr(watcher, "assemble_graph", assembling)
        monkeypatch.setattr(mcp_runs_core, "compute_score", scoring)


@pytest.fixture
def work(monkeypatch: pytest.MonkeyPatch) -> _Work:
    return _Work(monkeypatch)


def _score(root: Path, *, internal_only: bool = True):
    return run_score(
        root, internal_only=internal_only, record=False, strict=False, strict_tolerance=0.0
    )


def _warm(root: Path) -> nx.DiGraph:
    return mcp_runs_core._load_graph(root, internal_only=False)


def _view(graph: nx.DiGraph) -> tuple:
    return (
        graph_to_dict(graph),
        list(graph.nodes),
        list(graph.edges),
        {n: list(graph.pred[n]) for n in graph.nodes},
        dict(graph.graph),
    )


def _cold(root: Path) -> nx.DiGraph:
    return build_graph(root, **graph_kwargs(root))


def test_a_repeat_call_on_an_unchanged_tree_assembles_and_scores_nothing(project, work):
    first = _score(project)
    assert (work.assembled, work.scored) == (1, 1)

    assert _score(project) == first
    assert (work.assembled, work.scored) == (1, 1)
    assert _view(_warm(project)) == _view(_cold(project))
    assert work.assembled == 1


def test_a_reused_graph_keeps_the_order_a_cold_build_has(project, work):
    # `a` calls into `sub` without importing it, an edge added in the second
    # pass, after `z`'s import: a copy of the graph would list them the other way.
    _write(project, "pkg/sub.py", "def f():\n    return 1\n")
    _write(project, "pkg/a.py", "import pkg\n\ndef g():\n    return pkg.sub.f()\n")
    _write(project, "pkg/z.py", "from pkg import sub\n")
    cold = _cold(project)
    assert list(cold.pred["pkg.sub"]) == ["pkg.z", "pkg.a"]
    assert list(cold.copy().pred["pkg.sub"]) == ["pkg.a", "pkg.z"]

    _warm(project)

    assert _view(_warm(project)) == _view(cold)
    assert work.assembled == 1


def test_a_touch_that_changes_no_content_reuses(project, work):
    _score(project)
    os.utime(project / "pkg/a.py")
    _score(project)
    assert (work.assembled, work.scored) == (1, 1)


def test_a_changed_file_is_assembled_and_scored_again(project, work):
    before = _score(project)
    _write(project, "pkg/b.py", "def g():\n    return 1\n")  # breaks the cycle

    after = _score(project)

    assert (work.assembled, work.scored) == (2, 2)
    assert before.inputs.cycle_count == 1
    assert after.inputs.cycle_count == 0
    assert after.overall == compute_score(internal_subgraph(_cold(project))).overall


def test_each_scope_keeps_its_own_score(project, work):
    internal = _score(project)
    everything = _score(project, internal_only=False)

    assert internal.inputs.module_count == 4
    assert everything.inputs.module_count == 5  # and `os`
    assert (work.assembled, work.scored) == (1, 2)
    assert _score(project) == internal
    assert _score(project, internal_only=False) == everything
    assert work.scored == 2


def _add_file(root: Path) -> None:
    _write(root, "pkg/d.py", "from pkg import c\n")


def _remove_file(root: Path) -> None:
    (root / "pkg/c.py").unlink()


def _rename_file(root: Path) -> None:
    # The parses are the same, in the same order: only the module list moved.
    (root / "pkg/c.py").rename(root / "pkg/d.py")


def _add_directory(root: Path) -> None:
    _write(root, "pkg/sub/__init__.py", "from pkg import a\n")


def _drop_package_marker(root: Path) -> None:
    _write(root, "other/__init__.py", "")
    (root / "pkg/__init__.py").unlink()


def _same_size_edit_with_restored_mtime(root: Path) -> None:
    path = root / "pkg/c.py"
    before = path.stat()
    path.write_text("from pkg import b\n", encoding="utf-8")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert path.stat().st_size == before.st_size


def _exclude_a_directory(root: Path) -> None:
    _write(root, "archy.yaml", "exclude: [sub]\nlayers:\n  all:\n    modules: ['pkg.**']\n")


def _declare_a_root(root: Path) -> None:
    _write(root, "archy.yaml", "roots: [libs/space]\nlayers:\n  all:\n    modules: ['pkg.**']\n")


def _add_script(root: Path) -> None:
    _write(root, "pyproject.toml", '[project.scripts]\nrun = "pkg.a:f"\n')


def _break_pyproject(root: Path) -> None:
    _write(root, "pyproject.toml", "[project\n")


@pytest.mark.parametrize(
    "change",
    [
        _add_file,
        _remove_file,
        _rename_file,
        _add_directory,
        _drop_package_marker,
        _same_size_edit_with_restored_mtime,
        _exclude_a_directory,
        _declare_a_root,
        _add_script,
        _break_pyproject,
    ],
)
def test_a_changed_input_is_assembled_again(project, work, change: Callable[[Path], None]):
    _write(project, "sub/__init__.py", "")
    _write(project, "libs/space/thing.py", "import pkg\n")
    before = _view(_warm(project))

    change(project)
    after = _view(_warm(project))

    assert work.assembled == 2
    assert after == _view(_cold(project))
    assert after != before, "the change has to be one a graph can show"


def test_a_changed_or_removed_script_target_is_assembled_again(project, work):
    _add_script(project)
    assert _warm(project).graph["entrypoints"].keys() == {"pkg.a"}

    _write(project, "pyproject.toml", '[project.scripts]\nrun = "pkg.b:g"\n')
    assert _warm(project).graph["entrypoints"].keys() == {"pkg.b"}
    (project / "pyproject.toml").unlink()
    assert _warm(project).graph["entrypoints"] == {}
    assert work.assembled == 3


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a permission refusal"
)
def test_a_directory_that_stops_being_readable_is_reported(project, work):
    # No Python in it, so the module list and every parse stay as they were.
    _write(project, "data/notes.txt", "")
    assert _warm(project).graph["unreadable_dirs"] == ()

    (project / "data").chmod(0)
    try:
        with pytest.warns(UserWarning, match="cannot read directory"):
            locked = _warm(project)
    finally:
        (project / "data").chmod(0o755)

    assert locked.graph["unreadable_dirs"] == ("data",)
    assert _warm(project).graph["unreadable_dirs"] == ()
    assert work.assembled == 3


def _namespace_project(project: Path) -> Path:
    """A directory the scan imports by name, and an `__init__.py` only assembly can see.

    `acme/__init__.py` links into an ignored directory, so discovery never lists
    it: creating or removing it changes no module and no parse, only what
    assembly reads to decide whether `acme` is a namespace. Returns the path of
    the link, which is left for the test to create.
    """
    _write(project, "acme/web/__init__.py", "")
    _write(project, "acme/web/views.py", "import acme\n")
    _write(project, "node_modules/marker.py", "")
    return project / "acme/__init__.py"


def _link(marker: Path) -> None:
    marker.symlink_to(marker.parent.parent / "node_modules/marker.py")


def _gaps(project: Path) -> list[str]:
    return [g.name for g in _warm(project).graph["namespace_gaps"]]


def test_a_file_only_assembly_reads_is_part_of_the_key(project, work):
    marker = _namespace_project(project)
    modules = set(_warm(project).nodes)
    assert _gaps(project) == ["acme"]

    _link(marker)

    assert _gaps(project) == []
    assert set(_warm(project).nodes) == modules, "no module may move, or this proves nothing"
    assert work.assembled == 2
    assert _view(_warm(project)) == _view(_cold(project))


def test_a_graph_assembled_while_its_inputs_moved_is_not_kept(project, monkeypatch):
    marker = _namespace_project(project)
    assemble = watcher.assemble_graph

    def assemble_during_a_write(*args, **kwargs):
        _link(marker)
        return assemble(*args, **kwargs)

    monkeypatch.setattr(watcher, "assemble_graph", assemble_during_a_write)
    assert _gaps(project) == []
    monkeypatch.setattr(watcher, "assemble_graph", assemble)
    # Back to what was probed before that assembly, so a kept graph would match.
    marker.unlink()

    assert _gaps(project) == ["acme"]


@pytest.mark.parametrize("calls_before", [0, 1], ids=["first-build", "reused-build"])
def test_what_a_caller_does_to_its_graph_stays_with_it(project, calls_before):
    for _ in range(calls_before):
        _warm(project)
    mine = _warm(project)
    mine.remove_node("os")
    mine.nodes["pkg.a"]["cc_max"] = 99
    mine["pkg.a"]["pkg.b"]["kinds"] = ()
    mine.graph["entrypoints"]["pkg.a"] = "mine"

    assert _view(_warm(project)) == _view(_cold(project))


def test_a_stub_leaf_parses_the_same_warm_and_cold(project, tmp_path):
    _write(project, "pkg/stub.pyi", "import os\nfrom pkg import a\n")
    (project / "pkg/ext.so").write_bytes(b"import os\n")

    cold = build_graph(project)
    warm = build_graph_cached(project, db_path=tmp_path / "index.db")

    assert {"pkg.stub", "pkg.ext"} <= set(cold.nodes)
    assert graph_to_dict(warm) == graph_to_dict(cold)
