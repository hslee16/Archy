from __future__ import annotations

import json as _json
import os
import shutil
import subprocess
from pathlib import Path

import networkx as nx
import pytest
from click.testing import CliRunner
from pydantic import ValidationError

from archy import coupling
from archy.cli import main
from archy.cli_git import _cochange_or_exit, _CouplingOptions
from archy.coupling import (
    CoChangeData,
    CouplingPair,
    co_changed_with,
    compute_coupling,
    git_cochange,
    internal_module_paths,
)
from archy.disk_names import DiskNames
from archy.impact import Impact
from archy.mcp_runs import run_impact
from archy.mcp_runs_git import run_duplicates
from archy.mcp_runs_graph import _with_co_changed

posix_only = pytest.mark.skipif(os.name == "nt", reason="these filenames are not legal on Windows")

# --------------------------------------------------------------------------- #
# compute_coupling unit tests (constructed graph + CoChangeData, no disk)
# --------------------------------------------------------------------------- #


def _graph(modules: dict[str, str], edges: list[tuple[str, str]] | None = None) -> nx.DiGraph:
    """Graph whose internal nodes carry the given qualname -> path mapping."""
    g: nx.DiGraph = nx.DiGraph()
    for qual, path in modules.items():
        g.add_node(qual, path=path, external=False)
    for src, dst in edges or []:
        g.add_edge(src, dst)
    return g


def _cochange(counts: dict[str, int], pairs: dict[tuple[str, str], int]) -> CoChangeData:
    return CoChangeData(counts=counts, pair_support=pairs)


def test_confidence_is_support_over_rarer_count():
    g = _graph({"pkg.a": "/a.py", "pkg.b": "/b.py"})
    co = _cochange({"/a.py": 20, "/b.py": 10}, {("/a.py", "/b.py"): 8})
    [pair] = compute_coupling(g, co, min_support=1, min_confidence=0.0)
    # 8 co-change / min(20, 10) = 0.8, keyed off the rarer (b) module's history.
    assert pair.confidence == pytest.approx(0.8)
    assert pair.support == 8
    assert (pair.module_a, pair.module_b) == ("pkg.a", "pkg.b")


def test_structural_edge_pair_is_excluded():
    # a -> b import edge means the graph already captures this coupling.
    g = _graph({"pkg.a": "/a.py", "pkg.b": "/b.py"}, edges=[("pkg.a", "pkg.b")])
    co = _cochange({"/a.py": 10, "/b.py": 10}, {("/a.py", "/b.py"): 9})
    assert compute_coupling(g, co, min_support=1, min_confidence=0.0) == []


def test_reverse_structural_edge_also_excluded():
    g = _graph({"pkg.a": "/a.py", "pkg.b": "/b.py"}, edges=[("pkg.b", "pkg.a")])
    co = _cochange({"/a.py": 10, "/b.py": 10}, {("/a.py", "/b.py"): 9})
    assert compute_coupling(g, co, min_support=1, min_confidence=0.0) == []


def test_pair_with_non_module_endpoint_is_dropped():
    # /b.py maps to no graph node (e.g. a script outside the module set).
    g = _graph({"pkg.a": "/a.py"})
    co = _cochange({"/a.py": 10, "/b.py": 10}, {("/a.py", "/b.py"): 9})
    assert compute_coupling(g, co, min_support=1, min_confidence=0.0) == []


def test_pair_with_count_missing_is_skipped_not_raised():
    # Defensive: a pair key absent from `counts` (only reachable via malformed
    # CoChangeData) is skipped via the zero-denominator guard, not a KeyError.
    g = _graph({"pkg.a": "/a.py", "pkg.b": "/b.py"})
    co = _cochange({"/a.py": 10}, {("/a.py", "/b.py"): 9})  # /b.py missing
    assert compute_coupling(g, co, min_support=1, min_confidence=0.0) == []


def test_coupling_defaults():
    assert coupling.DEFAULT_MIN_SUPPORT == 5
    assert coupling.DEFAULT_MIN_CONFIDENCE == 0.5
    assert coupling.DEFAULT_MAX_COMMIT_FILES == 30


def test_default_thresholds_keep_five_shared_commits_but_not_four(tmp_path: Path):
    a, b, c = (_p(tmp_path, name) for name in ("a.py", "b.py", "c.py"))
    g = _graph({"a": a, "b": b, "c": c})
    # a and b meet both floors exactly. Every change to c also touches a.
    co = _cochange({a: 10, b: 10, c: 4}, {_key(a, b): 5, _key(a, c): 4})

    [pair] = compute_coupling(g, co)
    assert (pair.module_a, pair.module_b, pair.support, pair.confidence) == ("a", "b", 5, 0.5)


def test_min_support_floor():
    g = _graph({"pkg.a": "/a.py", "pkg.b": "/b.py"})
    co = _cochange({"/a.py": 4, "/b.py": 4}, {("/a.py", "/b.py"): 4})
    assert compute_coupling(g, co, min_support=5, min_confidence=0.0) == []
    assert len(compute_coupling(g, co, min_support=4, min_confidence=0.0)) == 1


def test_min_confidence_floor():
    g = _graph({"pkg.a": "/a.py", "pkg.b": "/b.py"})
    co = _cochange({"/a.py": 10, "/b.py": 10}, {("/a.py", "/b.py"): 4})  # conf 0.4
    assert compute_coupling(g, co, min_support=1, min_confidence=0.5) == []
    assert len(compute_coupling(g, co, min_support=1, min_confidence=0.4)) == 1


def test_ranked_by_confidence_then_support():
    g = _graph({"a": "/a.py", "b": "/b.py", "c": "/c.py", "d": "/d.py"})
    co = _cochange(
        {"/a.py": 10, "/b.py": 10, "/c.py": 10, "/d.py": 10},
        {("/a.py", "/b.py"): 9, ("/c.py", "/d.py"): 5},  # conf 0.9 vs 0.5
    )
    rows = compute_coupling(g, co, min_support=1, min_confidence=0.0)
    assert [(r.module_a, r.module_b) for r in rows] == [("a", "b"), ("c", "d")]


def test_deterministic_module_ordering_and_paired_fields():
    # Path order (/a, /z) is the reverse of qualname order (a.mod, z.mod), so only the
    # qualname decides which side is `module_a`.
    g = _graph({"a.mod": "/z.py", "z.mod": "/a.py"})
    co = _cochange({"/z.py": 5, "/a.py": 10}, {("/a.py", "/z.py"): 5})
    [pair] = compute_coupling(g, co, min_support=1, min_confidence=0.0)
    # module_a is the alphabetically-first qualname, with its own path + count.
    assert pair.module_a == "a.mod" and pair.path_a == "/z.py" and pair.count_a == 5
    assert pair.module_b == "z.mod" and pair.path_b == "/a.py" and pair.count_b == 10


def test_internal_module_paths_skips_external_and_pathless():
    g: nx.DiGraph = nx.DiGraph()
    g.add_node("pkg.a", path="/a.py", external=False)
    g.add_node("ext", external=True)
    g.add_node("nopath", external=False)
    assert internal_module_paths(g) == {str(Path("/a.py").resolve()): ("pkg.a",)}


# --------------------------------------------------------------------------- #
# co_changed_with: the directional overlay for archy_impact (#131 -> impact)
# --------------------------------------------------------------------------- #


def test_co_changed_with_surfaces_hidden_partner():
    g = _graph({"a": "/a.py", "b": "/b.py"})
    co = _cochange({"/a.py": 10, "/b.py": 10}, {("/a.py", "/b.py"): 9})
    [hint] = co_changed_with(g, co, frozenset({"a"}), min_support=1, min_confidence=0.0)
    # Directional: b co-changes with the edited a, and carries b's own path.
    assert hint.module == "b" and hint.coupled_to == "a" and hint.path == "/b.py"
    assert hint.confidence > 0 and hint.support == 9


def test_co_changed_with_breaks_confidence_ties_by_support_before_name(tmp_path: Path):
    a, b, z = (_p(tmp_path, name) for name in ("a.py", "b.py", "z.py"))
    g = _graph({"a": a, "b": b, "z": z})
    co = _cochange({a: 11, b: 5, z: 6}, {_key(a, b): 5, _key(a, z): 6})

    hints = co_changed_with(g, co, frozenset({"a"}))
    assert [(h.module, h.confidence, h.support) for h in hints] == [("z", 1.0, 6), ("b", 1.0, 5)]


def test_co_changed_with_skips_pair_fully_inside_targets():
    # Both endpoints edited -> not a "check this other module" hint.
    g = _graph({"a": "/a.py", "b": "/b.py"})
    co = _cochange({"/a.py": 10, "/b.py": 10}, {("/a.py", "/b.py"): 9})
    assert co_changed_with(g, co, frozenset({"a", "b"}), min_support=1, min_confidence=0.0) == []


def test_co_changed_with_excludes_already_impacted_partner():
    # b is already in the structural blast radius, so it is not a hidden hint.
    g = _graph({"a": "/a.py", "b": "/b.py"})
    co = _cochange({"/a.py": 10, "/b.py": 10}, {("/a.py", "/b.py"): 9})
    assert (
        co_changed_with(
            g, co, frozenset({"a"}), exclude=frozenset({"b"}), min_support=1, min_confidence=0.0
        )
        == []
    )


def test_co_changed_with_ignores_structurally_connected_and_untargeted():
    # a->b edge means compute_coupling drops the pair (graph already sees it);
    # (c,d) touches no target. Only the no-edge, one-target pair (a,e) survives.
    g = _graph(
        {"a": "/a.py", "b": "/b.py", "c": "/c.py", "d": "/d.py", "e": "/e.py"},
        edges=[("a", "b")],
    )
    co = _cochange(
        {"/a.py": 10, "/b.py": 10, "/c.py": 10, "/d.py": 10, "/e.py": 10},
        {("/a.py", "/b.py"): 9, ("/c.py", "/d.py"): 9, ("/a.py", "/e.py"): 8},
    )
    hints = co_changed_with(g, co, frozenset({"a"}), min_support=1, min_confidence=0.0)
    assert [(h.module, h.coupled_to) for h in hints] == [("e", "a")]


# --------------------------------------------------------------------------- #
# git_cochange real-git tests (tmp_path)
# --------------------------------------------------------------------------- #


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _init_repo(repo: Path) -> None:
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "commit.gpgsign", "false")
    # Detached auto-maintenance can hold `.git/objects/maintenance.lock` mid-copy (#1449).
    _git(repo, "config", "maintenance.auto", "false")
    _git(repo, "config", "gc.auto", "0")


def _write(repo: Path, name: str, body: str) -> None:
    (repo / name).write_text(body)


def _p(repo: Path, name: str) -> str:
    """The resolved absolute path string a graph node / git_cochange key uses."""
    return str((repo / name).resolve())


def _key(a: str, b: str) -> tuple[str, str]:
    """The sorted pair key git_cochange stores (order-independent)."""
    return (min(a, b), max(a, b))


def test_git_cochange_returns_none_outside_repo(tmp_path: Path):
    assert git_cochange(tmp_path) is None


@pytest.mark.parametrize("show_root", ["true", "false"])
def test_git_cochange_counts_pair_support(tmp_path: Path, show_root: str):
    repo = tmp_path
    _init_repo(repo)
    _git(repo, "config", "log.showRoot", show_root)
    # a's count (4) exceeds the pair support (3) because the 4th commit touched
    # a alone, so min(count_a, count_b) is b's 3 - the coupling denominator.
    for i in range(3):
        _write(repo, "a.py", f"x = {i}\n")
        _write(repo, "b.py", f"y = {i}\n")
        _git(repo, "add", "a.py", "b.py")
        _git(repo, "commit", "-q", "-m", f"both {i}")
    _write(repo, "a.py", "x = 99\n")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-q", "-m", "a only")

    data = git_cochange(repo)
    assert data is not None
    a, b = _p(repo, "a.py"), _p(repo, "b.py")
    assert data.counts[a] == 4 and data.counts[b] == 3
    assert data.pair_support[_key(a, b)] == 3


def test_git_cochange_is_independent_of_log_show_root(tmp_path: Path):
    repo = tmp_path
    _init_repo(repo)
    for i in range(2):
        _write(repo, "a.py", f"x = {i}\n")
        _write(repo, "b.py", f"y = {i}\n")
        _git(repo, "add", "a.py", "b.py")
        _git(repo, "commit", "-q", "-m", f"both {i}")

    before = git_cochange(repo)
    _git(repo, "config", "log.showRoot", "false")
    after = git_cochange(repo)
    assert before is not None and after is not None
    a, b = _p(repo, "a.py"), _p(repo, "b.py")

    assert (after.counts, after.pair_support) == (before.counts, before.pair_support)
    assert after.counts == {a: 2, b: 2}
    assert after.pair_support == {_key(a, b): 2}


@posix_only
def test_git_cochange_counts_paths_git_would_c_quote(tmp_path: Path):
    """#1628: `-z` keeps quoted, tabbed and newline-bearing paths in one commit."""
    repo = tmp_path
    _init_repo(repo)
    names = [
        "pkg/back\\slash.py",
        'pkg/q"dir.py',
        "pkg/tab\tname.py",
        "pkg/new\nline.py",
    ]
    for name in names:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x = 0\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")

    for revision in range(1, 3):
        for name in names:
            (repo / name).write_text(f"x = {revision}\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", f"revision {revision}")

    data = git_cochange(repo)
    assert data is not None
    assert {name: data.counts[_p(repo, name)] for name in names} == {name: 3 for name in names}


def test_git_cochange_folds_rename_into_pair(tmp_path: Path):
    repo = tmp_path
    _init_repo(repo)
    _write(repo, "a.py", "x = 0\n")
    _write(repo, "b.py", "y = 0\n")
    _git(repo, "add", "a.py", "b.py")
    _git(repo, "commit", "-q", "-m", "init both")
    _git(repo, "mv", "a.py", "renamed.py")
    _write(repo, "b.py", "y = 1\n")
    _git(repo, "add", "renamed.py", "b.py")
    _git(repo, "commit", "-q", "-m", "rename a + touch b")

    data = git_cochange(repo)
    assert data is not None
    renamed, b = _p(repo, "renamed.py"), _p(repo, "b.py")
    # Both commits touched the (a->renamed) file together with b, folded onto
    # the current path, so support is 2 - not split across old/new names.
    assert data.pair_support[_key(renamed, b)] == 2


def test_git_cochange_normalizes_each_folded_path_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = tmp_path
    _init_repo(repo)
    _write(repo, "a.py", "x = 0\n")
    _write(repo, "b.py", "y = 0\n")
    _git(repo, "add", "a.py", "b.py")
    _git(repo, "commit", "-qm", "initial")
    _write(repo, "a.py", "x = 1\n")
    _write(repo, "b.py", "y = 1\n")
    _git(repo, "commit", "-qam", "change both")
    _git(repo, "mv", "a.py", "renamed.py")
    _git(repo, "commit", "-qm", "rename")
    _write(repo, "renamed.py", "x = 2\n")
    _write(repo, "b.py", "y = 2\n")
    _git(repo, "commit", "-qam", "change both again")

    calls: list[str] = []
    normalize = coupling.normalize_py_path

    def count_normalizations(root: Path, path: str, names: DiskNames) -> str | None:
        calls.append(path)
        return normalize(root, path, names)

    monkeypatch.setattr(coupling, "normalize_py_path", count_normalizations)
    data = git_cochange(repo)
    assert data is not None
    renamed, peer = _p(repo, "renamed.py"), _p(repo, "b.py")
    assert data.counts == {renamed: 4, peer: 3}
    assert data.pair_support == {_key(renamed, peer): 3}
    assert sorted(calls) == ["b.py", "renamed.py"]


def test_git_cochange_keeps_pair_support_across_a_rename_back(tmp_path: Path):
    repo = tmp_path
    _init_repo(repo)
    _write(repo, "core.py", "x = 0\n")
    _write(repo, "peer.py", "y = 0\n")
    _git(repo, "add", "core.py", "peer.py")
    _git(repo, "commit", "-qm", "init both")
    _git(repo, "mv", "core.py", "engine.py")
    _git(repo, "commit", "-qm", "rename core")
    _write(repo, "engine.py", "x = 1\n")
    _write(repo, "peer.py", "y = 1\n")
    _git(repo, "commit", "-qam", "change both under the temporary name")
    _git(repo, "mv", "engine.py", "core.py")
    _git(repo, "commit", "-qm", "rename back")

    data = git_cochange(repo)
    assert data is not None
    core, peer = _p(repo, "core.py"), _p(repo, "peer.py")
    assert data.counts == {core: 4, peer: 2}
    assert data.pair_support == {_key(core, peer): 2}


def test_git_cochange_skips_sweeping_commit(tmp_path: Path):
    repo = tmp_path
    _init_repo(repo)
    # 4 files in the sweep so it exceeds cap=3 below; 2 also touched in a
    # focused commit, so the same pair is reachable with or without the sweep.
    for name in ("a.py", "b.py", "c.py", "d.py"):
        _write(repo, name, "v = 0\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "sweep")
    _write(repo, "a.py", "v = 1\n")
    _write(repo, "b.py", "v = 1\n")
    _git(repo, "add", "a.py", "b.py")
    _git(repo, "commit", "-q", "-m", "focused a+b")

    a, b = _p(repo, "a.py"), _p(repo, "b.py")
    key = _key(a, b)
    # cap=3 drops the 4-file sweep, leaving only the focused commit's pair.
    capped = git_cochange(repo, max_commit_files=3)
    assert capped is not None
    assert capped.pair_support[key] == 1
    assert capped.counts[a] == 1  # only the focused commit counts
    # cap=10 keeps both commits: the pair is supported by sweep + focused = 2.
    uncapped = git_cochange(repo, max_commit_files=10)
    assert uncapped is not None
    assert uncapped.pair_support[key] == 2


def test_git_cochange_keep_paths_restricts_counting(tmp_path: Path):
    repo = tmp_path
    _init_repo(repo)
    _write(repo, "a.py", "x = 0\n")
    _write(repo, "b.py", "y = 0\n")
    _write(repo, "vendor.py", "z = 0\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "all three")

    a, b = _p(repo, "a.py"), _p(repo, "b.py")
    data = git_cochange(repo, keep_paths=frozenset({a, b}))
    assert data is not None
    # vendor.py is outside keep_paths, so no pair references it.
    assert set(data.counts) == {a, b}
    assert list(data.pair_support) == [_key(a, b)]


def test_git_cochange_ignores_non_python(tmp_path: Path):
    repo = tmp_path
    _init_repo(repo)
    _write(repo, "a.py", "x = 0\n")
    _write(repo, "README.md", "hi\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")

    data = git_cochange(repo)
    assert data is not None
    assert set(data.counts) == {_p(repo, "a.py")}
    assert data.pair_support == {}  # a.py alone -> no pair


# --------------------------------------------------------------------------- #
# CLI smoke
# --------------------------------------------------------------------------- #


def _make_coupled_project(repo: Path) -> None:
    _init_repo(repo)
    pkg = repo / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    # a and b co-change but never import each other -> a hidden-coupling pair.
    for i in range(6):
        (pkg / "a.py").write_text(f"VALUE_A = {i}\n")
        (pkg / "b.py").write_text(f"VALUE_B = {i}\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", f"tick {i}")


def test_cli_coupling_min_confidence_excludes_zero_and_includes_one(tmp_path: Path):
    _make_coupled_project(tmp_path)
    runner = CliRunner()
    args = ["coupling", str(tmp_path), "--min-confidence"]

    zero = runner.invoke(main, [*args, "0"])
    assert zero.exit_code == 2, zero.output
    assert "in (0, 1]" in zero.output

    one = runner.invoke(main, [*args, "1.0"])
    assert one.exit_code == 0, one.output
    assert "pkg.a <-> pkg.b" in one.output


def test_cli_coupling_text_smoke(tmp_path: Path):
    _make_coupled_project(tmp_path)
    result = CliRunner().invoke(
        main, ["coupling", str(tmp_path), "--min-support", "3", "--min-confidence", "0.5"]
    )
    assert result.exit_code == 0, result.output
    assert "pkg.a <-> pkg.b" in result.output
    assert "hidden-coupling pair(s)" in result.output


def test_cli_coupling_json_smoke(tmp_path: Path):
    _make_coupled_project(tmp_path)
    result = CliRunner().invoke(
        main,
        [
            "coupling",
            str(tmp_path),
            "--min-support",
            "3",
            "--min-confidence",
            "0.5",
            "--format",
            "json",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = _json.loads(result.output)
    assert payload["total"] == 1
    assert payload["note"] is None
    pair = payload["pairs"][0]
    assert {pair["module_a"], pair["module_b"]} == {"pkg.a", "pkg.b"}
    assert pair["support"] == 6


def test_cli_coupling_empty_has_note(tmp_path: Path):
    _make_coupled_project(tmp_path)
    result = CliRunner().invoke(
        main, ["coupling", str(tmp_path), "--min-support", "999", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    payload = _json.loads(result.output)
    assert payload["total"] == 0
    assert "min-support" in payload["note"]


def test_cli_coupling_outside_git_errors(tmp_path: Path):
    (tmp_path / "m.py").write_text("x = 1\n")
    result = CliRunner().invoke(main, ["coupling", str(tmp_path)])
    assert result.exit_code != 0
    assert "not inside a git repository" in result.output


def test_cli_coupling_rejects_bad_flags(tmp_path: Path):
    _make_coupled_project(tmp_path)
    assert CliRunner().invoke(main, ["coupling", str(tmp_path), "--top", "0"]).exit_code != 0
    assert (
        CliRunner().invoke(main, ["coupling", str(tmp_path), "--min-support", "0"]).exit_code != 0
    )
    assert (
        CliRunner().invoke(main, ["coupling", str(tmp_path), "--min-confidence", "1.5"]).exit_code
        != 0
    )


def test_coupling_pair_is_frozen_model():
    p = CouplingPair(
        module_a="a",
        module_b="b",
        path_a="/a",
        path_b="/b",
        support=3,
        confidence=0.5,
        count_a=6,
        count_b=6,
    )
    with pytest.raises(ValidationError):
        p.support = 4  # ty: ignore[invalid-assignment]


# --------------------------------------------------------------------------- #
# archy_impact co_change piggyback (the MCP overlay)
# --------------------------------------------------------------------------- #


def test_run_impact_co_change_surfaces_hidden_partner(tmp_path: Path):
    _make_coupled_project(tmp_path)  # pkg.a and pkg.b co-change 6x, no import edge
    result = run_impact(tmp_path, files=[tmp_path / "pkg" / "a.py"], co_change=True)
    assert result.changed == ("pkg.a",)
    assert "pkg.b" not in result.impacted  # no structural edge -> not in blast radius
    hints = {(h.coupled_to, h.module) for h in result.co_changed}
    assert ("pkg.a", "pkg.b") in hints  # ...but surfaced as a hidden co-change


def test_run_impact_co_change_off_is_git_free_and_empty(tmp_path: Path):
    _make_coupled_project(tmp_path)
    result = run_impact(tmp_path, files=[tmp_path / "pkg" / "a.py"])  # co_change defaults False
    assert result.co_changed == ()


def test_run_impact_co_change_without_git_is_empty(tmp_path: Path):
    # A non-git project: co_change requested but best-effort, so no error, no hints.
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("VALUE = 1\n")
    result = run_impact(tmp_path, files=[pkg / "a.py"], co_change=True)
    assert result.co_changed == ()


@pytest.mark.parametrize("include_tests", [False, True])
def test_cli_cochange_classifies_relative_to_scan_root(tmp_path: Path, monkeypatch, include_tests):
    root = tmp_path / "tests" / "myproj"
    source = str(root / "app" / "a.py")
    test = str(root / "tests" / "a.py")
    outside = str(tmp_path / "tests" / "other" / "a.py")
    graph = _graph({"app.a": source, "tests.a": test, "other.a": outside})

    def cochange(path, *, since, keep_paths):
        return CoChangeData(dict.fromkeys(keep_paths, 7), {})

    monkeypatch.setattr("archy.cli_git.git_cochange", cochange)
    opts = _CouplingOptions(
        top_n=20,
        since=None,
        min_support=5,
        min_confidence=0.5,
        include_tests=include_tests,
        fmt="json",
    )
    result = _cochange_or_exit(root, graph, opts)
    expected = {source, test, outside} if include_tests else {source}
    assert result.counts == dict.fromkeys(expected, 7)


def test_mcp_cochange_classifies_relative_to_scan_root(tmp_path: Path, monkeypatch):
    root = tmp_path / "tests" / "myproj"
    paths = {
        "app.a": str(root / "app" / "a.py"),
        "app.b": str(root / "app" / "b.py"),
        "tests.a": str(root / "tests" / "a.py"),
        "other.a": str(tmp_path / "tests" / "other" / "a.py"),
    }
    graph = _graph(paths)

    def cochange(path, *, keep_paths):
        counts = dict.fromkeys(keep_paths, 7)
        pairs = {_key(paths["app.a"], p): 7 for p in keep_paths if p != paths["app.a"]}
        return CoChangeData(counts, pairs)

    monkeypatch.setattr("archy.mcp_runs_graph.git_cochange", cochange)
    impact = Impact(changed=("app.a",), impacted=(), unresolved=())
    result = _with_co_changed(root, graph, impact)
    assert [(h.coupled_to, h.module, h.support) for h in result.co_changed] == [
        ("app.a", "app.b", 7)
    ]


@pytest.mark.parametrize(
    "parent",
    [
        "plain",
        "tests",
        "test",
        "third_party",
        "site-packages",
        "_vendor",
        "vendored",
        "module_utils",
    ],
)
def test_checkout_parent_does_not_change_coupling_or_duplicates(tmp_path: Path, parent: str):
    plain = tmp_path / "control" / "myproj"
    plain.mkdir(parents=True)
    _init_repo(plain)
    app = plain / "app"
    app.mkdir()
    (app / "__init__.py").write_text("", encoding="utf-8")
    body = (
        "def collect(xs):\n    out = []\n    for x in xs:\n"
        "        if x > 0:\n            out.append(x)\n    return out\n"
    )
    for i in range(7):
        for name in ("a.py", "b.py"):
            (app / name).write_text(f"# revision {i}\n{body}", encoding="utf-8")
        _git(plain, "add", "-A")
        _git(plain, "commit", "-q", "-m", f"both {i}")
    checkout = tmp_path / parent / "myproj"
    shutil.copytree(plain, checkout)

    for root in (plain, checkout):
        result = CliRunner().invoke(main, ["coupling", str(root), "--format", "json"])
        assert result.exit_code == 0, result.output
        payload = _json.loads(result.output)
        assert payload["total"] == 1
        [pair] = payload["pairs"]
        assert {pair["module_a"], pair["module_b"]} == {"app.a", "app.b"}
        assert pair["support"] == 7

        impact = run_impact(root, files=[root / "app" / "a.py"], co_change=True)
        assert [(h.coupled_to, h.module, h.support) for h in impact.co_changed] == [
            ("app.a", "app.b", 7)
        ]

        duplicates = CliRunner().invoke(
            main, ["duplicates", str(root), "--min-nodes", "5", "--format", "json"]
        )
        assert duplicates.exit_code == 0, duplicates.output
        duplicate_payload = _json.loads(duplicates.output)
        assert duplicate_payload["total"] == 1
        assert duplicate_payload["variant_total"] == 0
        assert duplicate_payload["exact_total"] == 1

        mcp_payload = run_duplicates(
            root, response_format="full", min_nodes=5, top_n=20, members=2
        ).model_dump()
        assert mcp_payload["total"] == 1
        assert mcp_payload["variant_total"] == 0
        assert mcp_payload["exact_total"] == 1


def test_the_test_repo_helper_turns_git_auto_maintenance_off(tmp_path: Path):
    """A detached `git maintenance` holds `.git/objects/maintenance.lock` mid-copy (#1449)."""
    _init_repo(tmp_path)

    def setting(key: str) -> str:
        return subprocess.run(
            ["git", "-C", str(tmp_path), "config", "--get", key],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    assert setting("maintenance.auto") == "false"
    assert setting("gc.auto") == "0"
