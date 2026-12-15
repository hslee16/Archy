"""The server's cache above the parse layer: reused when nothing moved, never when it did (#814).

Every input case asserts two things: that the next call did the work again, and
that its answer equals a cold build's. The second alone would pass with no cache
at all, and the first alone with a cache that rebuilt the wrong graph.
"""

from __future__ import annotations

import os
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path

import networkx as nx
import pytest

from archy import diff as diff_module
from archy import graph as graph_module
from archy import graph_discovery, mcp_runs_core, watcher
from archy import index as index_module
from archy.diff import DiffReport
from archy.graph import (
    assemble_from_inputs,
    assembly_inputs,
    build_graph,
    graph_to_dict,
    internal_subgraph,
    parse_project,
)
from archy.index import _dump_parse, build_graph_cached, load_cached_parse
from archy.mcp_runs import run_diff, run_score, run_simulate, run_snapshot
from archy.parser import parse_file
from archy.scan_config import graph_kwargs
from archy.score import compute_score
from archy.simulate import EdgeSpec, find_simulate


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
        assemble, score = watcher.assemble_from_inputs, mcp_runs_core.compute_score

        def assembling(*args, **kwargs):
            self.assembled += 1
            return assemble(*args, **kwargs)

        def scoring(*args, **kwargs):
            self.scored += 1
            return score(*args, **kwargs)

        monkeypatch.setattr(watcher, "assemble_from_inputs", assembling)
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
    cold = _cold(project)
    assert internal.inputs == compute_score(internal_subgraph(cold)).inputs
    assert everything.inputs == compute_score(cold).inputs
    assert everything.overall == compute_score(cold).overall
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


def _package_marker(root: Path) -> tuple[Callable[[], None], Callable[[], None]]:
    """`app.yaml` is a package; without its marker, `import yaml` is a namespace gap."""
    _write(root, "app/__init__.py", "")
    _write(root, "app/main.py", "import yaml\n")
    _write(root, "app/yaml/__init__.py", "")
    marker = root / "app/yaml/__init__.py"
    return marker.unlink, lambda: marker.write_text("", encoding="utf-8")


def _new_pyproject(root: Path) -> tuple[Callable[[], None], Callable[[], None]]:
    return lambda: _add_script(root), (root / "pyproject.toml").unlink


def _edited_pyproject(root: Path) -> tuple[Callable[[], None], Callable[[], None]]:
    _add_script(root)
    before = (root / "pyproject.toml").read_text(encoding="utf-8")
    return (
        lambda: _write(root, "pyproject.toml", '[project.scripts]\nrun = "pkg.b:g"\n'),
        lambda: _write(root, "pyproject.toml", before),
    )


def _repository_marker(root: Path) -> tuple[Callable[[], None], Callable[[], None]]:
    """The marker above the scan root is what lets the walk reach this `pyproject.toml`."""
    _write(root.parent, "pyproject.toml", '[project.scripts]\nrun = "pkg.a:f"\n')
    marker = root.parent / ".hg"
    marker.mkdir()
    return marker.rmdir, marker.mkdir


def _during_assembly(
    monkeypatch: pytest.MonkeyPatch, before: Callable[[], None], after: Callable[[], None]
) -> None:
    """Once, run `before` as soon as the inputs are read and `after` as assembly ends.

    So anything the watcher or assembly reads again in between sees the change.
    """
    read, assemble = watcher.assembly_inputs, watcher.assemble_from_inputs

    def reading(*args, **kwargs):
        monkeypatch.setattr(watcher, "assembly_inputs", read)
        inputs = read(*args, **kwargs)
        before()
        return inputs

    def assembling(*args, **kwargs):
        monkeypatch.setattr(watcher, "assemble_from_inputs", assemble)
        try:
            return assemble(*args, **kwargs)
        finally:
            after()

    monkeypatch.setattr(watcher, "assembly_inputs", reading)
    monkeypatch.setattr(watcher, "assemble_from_inputs", assembling)


@pytest.mark.parametrize(
    "arrange", [_package_marker, _new_pyproject, _edited_pyproject, _repository_marker]
)
def test_an_input_changed_and_put_back_mid_assembly_leaves_no_trace(project, monkeypatch, arrange):
    change, restore = arrange(project)
    expected = _view(_cold(project))
    change()
    assert _view(_cold(project)) != expected  # the change is one a graph can show
    restore()
    _during_assembly(monkeypatch, change, restore)

    assert _score(project).namespace_gaps == ()
    assert _view(_warm(project)) == expected
    assert _view(_warm(project)) == expected
    assert _score(project).namespace_gaps == ()


def test_an_input_changed_mid_assembly_and_left_is_picked_up_next_call(project, monkeypatch):
    _during_assembly(monkeypatch, lambda: _add_script(project), lambda: None)

    assert _warm(project).graph["entrypoints"] == {}  # what was read before it
    assert _warm(project).graph["entrypoints"].keys() == {"pkg.a"}
    assert _view(_warm(project)) == _view(_cold(project))


def _filesystem_calls(run: Callable[[], object]) -> list[str]:
    """Names of the OS calls that read the filesystem while `run` runs.

    A profile hook sees the C calls however Python code reached them, which
    patching `os.stat` would not on every supported version.
    """
    reads = {"stat", "lstat", "open", "scandir", "listdir", "readlink", "access"}
    seen: list[str] = []

    def hook(frame, event, arg) -> None:
        module = getattr(arg, "__module__", None)
        if event != "c_call" or module not in {"posix", "nt", "_io", "io"}:
            return
        # `_path_splitroot`, `_path_normpath` and the like only handle strings.
        if arg.__name__ in reads or arg.__name__.startswith(("_path_exists", "_path_is")):
            seen.append(arg.__name__)

    previous = sys.getprofile()
    sys.setprofile(hook)
    try:
        run()
    finally:
        sys.setprofile(previous)
    return seen


def test_assembly_given_its_inputs_reads_nothing_from_disk(project):
    _add_script(project)
    _namespace_project(project)
    (project / ".hg").mkdir()
    modules, parses = parse_project(project)
    inputs = assembly_inputs(project, modules, unreadable_dirs=())
    built: list[nx.DiGraph] = []

    def assemble() -> None:
        built.append(assemble_from_inputs(modules, parses, inputs))

    assert _filesystem_calls(assemble) == []
    assert built[0].graph["entrypoints"] and built[0].graph["namespace_gaps"]
    # The hook has to be able to see a read, or the assertion above proves nothing.
    assert _filesystem_calls(lambda: assembly_inputs(project, modules, unreadable_dirs=()))


def test_a_module_that_moves_with_the_same_content_is_assembled_again(project, work):
    # One qualified name, one parse, two files: only the resolved path differs.
    _write(project, "data/one.txt", "from pkg import a\n")
    _write(project, "data/two.txt", "from pkg import a\n")
    link = project / "data/linked.py"
    link.symlink_to(project / "data/one.txt")
    assert _warm(project).nodes["data.linked"]["path"].endswith("one.txt")

    link.unlink()
    link.symlink_to(project / "data/two.txt")

    assert _warm(project).nodes["data.linked"]["path"].endswith("two.txt")
    assert work.assembled == 2
    assert _view(_warm(project)) == _view(_cold(project))


def test_a_cache_written_before_the_leaf_fix_is_not_read(project, tmp_path):
    _write(project, "pkg/stub.pyi", "import os\n")
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)
    # What schema 7 stored for the stub: a real parse of it, matched by stat.
    stub = project / "pkg/stub.pyi"
    conn = sqlite3.connect(db)
    conn.execute(
        "UPDATE files SET parse_json = ? WHERE path = ?",
        (_dump_parse(parse_file(stub)), str(stub)),
    )
    conn.execute("UPDATE schema_version SET version = 7")
    conn.commit()
    conn.close()

    warm = build_graph_cached(project, db_path=db)

    assert graph_to_dict(warm) == graph_to_dict(build_graph(project))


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


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
@pytest.mark.parametrize(
    ("rel", "kind"),
    [("pkg/e.so", "dir"), ("pkg/s.pyi", "mode-000"), ("pkg/x.so", "mode-000")],
    ids=["dir-named-like-an-extension", "unreadable-stub", "unreadable-extension"],
)
def test_an_unreadable_leaf_is_in_both_graphs(project, tmp_path, rel, kind):
    # #1293: the cold build never reads a leaf, so the cached one must not either.
    if kind != "dir" and os.geteuid() == 0:
        pytest.skip("root reads a mode-000 file")
    leaf = project / rel
    if kind == "dir":
        leaf.mkdir()
    else:
        leaf.write_text("import os\n")
        leaf.chmod(0)
    try:
        cold = build_graph(project)
        warm = build_graph_cached(project, db_path=tmp_path / "index.db")
        rewarm = build_graph_cached(project, db_path=tmp_path / "index.db")
    finally:
        if kind != "dir":
            leaf.chmod(0o644)

    qualname = rel.removesuffix(".so").removesuffix(".pyi").replace("/", ".")
    assert qualname in cold.nodes
    assert graph_to_dict(warm) == graph_to_dict(cold)
    assert graph_to_dict(rewarm) == graph_to_dict(cold)
    with sqlite3.connect(tmp_path / "index.db") as conn:
        rows = {path for (path,) in conn.execute("SELECT path FROM files")}
    assert str(leaf) in rows


def test_a_leaf_row_from_another_build_is_rewritten(project, tmp_path):
    # A leaf is never read, but its row must stay usable for `archy index status`.
    _write(project, "pkg/stub.pyi", "x: int\n")
    db = tmp_path / "index.db"
    build_graph_cached(project, db_path=db)
    stub = str(project / "pkg/stub.pyi")
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE files SET parse_json = '{}', last_parsed_at_ns = 0 WHERE path = ?", (stub,)
        )

    warm = build_graph_cached(project, db_path=db)

    assert graph_to_dict(warm) == graph_to_dict(build_graph(project))
    with sqlite3.connect(db) as conn:
        (parse_json,) = conn.execute(
            "SELECT parse_json FROM files WHERE path = ?", (stub,)
        ).fetchone()
    assert load_cached_parse(parse_json) is not None


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(lambda root: build_graph(root), id="build_graph"),
        pytest.param(
            lambda root: build_graph_cached(root, db_path=root / ".archy" / "t.db"),
            id="build_graph_cached",
        ),
    ],
)
def test_one_build_walks_the_tree_for_unreadable_directories_once(
    project: Path, monkeypatch: pytest.MonkeyPatch, build: Callable[[Path], nx.DiGraph]
):
    # Discovery already walks the tree to find unreadable directories, so a build
    # that asks again pays for a second full walk (#814). Count the walks.
    real = graph_discovery.unreadable_directories
    walks: list[Path] = []

    def counting(
        root: Path, ignored: frozenset[str], extra_roots: tuple[str, ...] = ()
    ) -> tuple[str, ...]:
        walks.append(root)
        return real(root, ignored, extra_roots)

    # Each module imported the name, so patch every binding a build could reach.
    for module in (graph_discovery, graph_module, index_module):
        if hasattr(module, "unreadable_directories"):
            monkeypatch.setattr(module, "unreadable_directories", counting)
    graph = build(project)
    assert graph.number_of_nodes() > 0, "the fixture must have modules, or nothing was walked"
    assert len(walks) == 1


def _snapshot_scored_by_diff(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count the calls `take_snapshot` makes to `compute_score` itself."""
    calls: list[int] = []
    real = diff_module.compute_score

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(diff_module, "compute_score", counting)
    return calls


def _cold_score(root: Path):
    return compute_score(internal_subgraph(_cold(root)))


def test_snapshot_and_diff_reuse_the_score_of_an_unchanged_tree(project, work, monkeypatch):
    in_snapshot = _snapshot_scored_by_diff(monkeypatch)
    _score(project)
    assert work.scored == 1

    snapshot = run_snapshot(project)
    assert snapshot.score == _cold_score(project), "the reused score must equal a cold one"
    report = run_diff(project, baseline=None, since=None, strict=False)
    # Baseline and current come from one tree, so every axis must be exactly unchanged.
    assert isinstance(report, DiffReport), report
    assert report.score_delta is not None
    assert report.score_delta.model_dump() == dict.fromkeys(report.score_delta.model_dump(), 0.0)
    assert (work.scored, len(in_snapshot)) == (1, 0), "neither call may score again"


def test_snapshot_scores_once_for_a_tree_nobody_scored_first(project, work, monkeypatch):
    in_snapshot = _snapshot_scored_by_diff(monkeypatch)
    first = run_snapshot(project)
    assert (work.scored, len(in_snapshot)) == (1, 0)
    assert first.score == _cold_score(project)
    run_snapshot(project)
    assert work.scored == 1


def test_snapshot_rescores_after_the_tree_changed(project, work, monkeypatch):
    in_snapshot = _snapshot_scored_by_diff(monkeypatch)
    before = run_snapshot(project)
    # A new import edge, so the score has a reason to move.
    _write(project, "pkg/c.py", "from pkg import a, b\n")
    after = run_snapshot(project)
    assert work.scored == 2 and not in_snapshot
    assert after.score == _cold_score(project)
    assert after.score != before.score, "the fixture edit must change the score"


_EDGE = EdgeSpec.model_validate({"from": "pkg.c", "to": "pkg.b"})


def _simulate(root: Path):
    # pkg.c imports pkg.a; adding c -> b is a real, resolvable hypothetical edge.
    return run_simulate(root, add=[_EDGE], remove=[])


def _cold_simulate(root: Path):
    cold = _cold(root)
    return find_simulate(
        internal_subgraph(cold), add=[_EDGE.as_pair()], remove=[], reach_graph=cold
    )


def _has_known_score(root: Path) -> bool:
    return mcp_runs_core._load_graph_pair_and_known_score(root)[2] is not None


def test_simulate_reuses_a_score_that_is_already_kept(project, work, monkeypatch):
    in_diff = _snapshot_scored_by_diff(monkeypatch)
    _score(project)
    assert work.scored == 1
    report = _simulate(project)
    # Only the hypothetical side is scored; the unchanged side comes from the cache.
    assert (work.scored, len(in_diff)) == (1, 1)
    assert report.score_delta == _cold_simulate(project).score_delta


def test_simulate_never_scores_the_whole_graph_just_to_keep_a_score(project, work, monkeypatch):
    # Simulate skips the call-weighted pass (#813); filling the cache for it would undo that.
    in_diff = _snapshot_scored_by_diff(monkeypatch)
    cold = _simulate(project)
    assert work.scored == 0, "the cached, call-weighted score must not be computed here"
    assert len(in_diff) == 2
    assert not _has_known_score(project)
    assert cold.score_delta == _cold_simulate(project).score_delta
    # And once a score call has kept it, simulate scores only the hypothetical side.
    _score(project)
    before = len(in_diff)
    _simulate(project)
    assert len(in_diff) - before == 1


def test_a_server_call_walks_the_tree_for_unreadable_directories_once(project, monkeypatch):
    # The MCP path goes through IndexManager, not build_graph: discovery already
    # walked the tree for them, and asking again was a second full walk per call (#814).
    real = graph_discovery.unreadable_directories
    walks: list[Path] = []

    def counting(
        root: Path, ignored: frozenset[str], extra_roots: tuple[str, ...] = ()
    ) -> tuple[str, ...]:
        walks.append(root)
        return real(root, ignored, extra_roots)

    for module in (graph_discovery, graph_module, index_module, watcher):
        if hasattr(module, "unreadable_directories"):
            monkeypatch.setattr(module, "unreadable_directories", counting)
    _score(project)
    # The first call creates the manager, whose scan-size guard discovers once more.
    assert len(walks) == 2, "first call: one for the size guard, one for the build"
    _score(project)
    assert len(walks) == 3, "a warm server call must walk exactly once"
