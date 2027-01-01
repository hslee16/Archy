"""The longest import chain behind `depth` (#1721)."""

from __future__ import annotations

import json
import random
import subprocess
from itertools import combinations
from pathlib import Path

import networkx as nx
import pytest
from click.testing import CliRunner

from archy import mcp_runs
from archy.cli import main
from archy.cli_render_depth import _depth_chain_lines
from archy.depth_chain import DepthChain, find_depth_chain


def _graph(*edges: tuple[str, str], paths: dict[str, str] | None = None) -> nx.DiGraph:
    g = nx.DiGraph()
    g.add_edges_from(edges)
    g.graph["relative_paths"] = paths or {}
    return g


def _chain(g: nx.DiGraph) -> DepthChain:
    found = find_depth_chain(g)
    assert found is not None
    return found


def _shown(chain: DepthChain) -> list[tuple[str, ...]]:
    return [s.modules for s in chain.steps]


def test_a_single_chain_is_reported_whole() -> None:
    g = _graph(("a", "b"), ("b", "c"), ("c", "d"))
    g.edges["a", "b"].update(lines=(3,), names=("x",))
    chain = _chain(g)

    assert (chain.depth, chain.ties) == (3, 1)
    assert _shown(chain) == [("a",), ("b",), ("c",), ("d",)]
    assert chain.hops[0].link.lines == (3,)
    assert chain.hops[0].link.names == ("x",)
    assert chain.hops[1].link.names is None


def test_two_disjoint_longest_chains_tie() -> None:
    chain = _chain(_graph(("a", "b"), ("b", "c"), ("x", "y"), ("y", "z")))

    assert (chain.depth, chain.ties) == (2, 2)
    assert _shown(chain) == [("a",), ("b",), ("c",)]


def test_a_shorter_side_branch_is_not_a_tie() -> None:
    chain = _chain(_graph(("a", "b"), ("b", "c"), ("c", "d"), ("x", "d")))

    assert (chain.depth, chain.ties) == (3, 1)


def test_a_cycle_is_one_step() -> None:
    g = _graph(("a", "p"), ("p", "q"), ("q", "p"), ("q", "z"), ("p", "z"))
    chain = _chain(g)

    assert (chain.depth, chain.ties) == (2, 1)
    assert _shown(chain) == [("a",), ("p", "q"), ("z",)]
    assert chain.steps[1].size == 2
    assert chain.hops[1].imports == 2


def test_a_large_cycle_names_five_members_and_counts_the_rest() -> None:
    ring = [f"r{i}" for i in range(7)]
    edges = list(zip(ring, ring[1:] + ring[:1], strict=True))
    chain = _chain(_graph(("a", "r0"), *edges))

    assert chain.steps[1].modules == ("r0", "r1", "r2", "r3", "r4")
    assert chain.steps[1].size == 7


def test_chains_that_start_in_a_test_are_counted() -> None:
    paths = {"a": "tests/test_a.py", "x": "pkg/x.py", "b": "pkg/b.py"}
    chain = _chain(_graph(("a", "b"), ("x", "b"), paths=paths))

    assert (chain.test_rooted, chain.test_rooted_ties, chain.ties) == (True, 1, 2)


def test_a_chain_from_source_code_is_not_test_rooted() -> None:
    paths = {"a": "pkg/a.py", "x": "tests/test_x.py"}
    chain = _chain(_graph(("a", "b"), ("x", "b"), paths=paths))

    assert (chain.test_rooted, chain.test_rooted_ties) == (False, 1)


def test_every_tied_chain_from_a_test_is_counted() -> None:
    chain = _chain(_graph(("a", "b"), ("a", "c"), paths={"a": "tests/test_a.py"}))

    assert (chain.ties, chain.test_rooted_ties) == (2, 2)


def test_the_text_elides_a_large_cycle() -> None:
    ring = [f"r{i}" for i in range(7)]
    edges = list(zip(ring, ring[1:] + ring[:1], strict=True))
    text = "\n".join(_depth_chain_lines(_chain(_graph(("a", "r0"), *edges))))

    assert "cycle of 7 modules (r0, r1, r2, r3, r4, +2 more)" in text


def _fan(width: int) -> nx.DiGraph:
    return _graph(*[e for i in range(width) for e in (("a", f"b{i:02}"), (f"b{i:02}", "c"))])


@pytest.mark.parametrize("g", [nx.DiGraph(), _graph(("a", "a")), _graph(("a", "b"), ("b", "a"))])
def test_depth_zero_has_no_chain(g: nx.DiGraph) -> None:
    assert find_depth_chain(g) is None


def _longest_paths(g: nx.DiGraph) -> list[list[str]]:
    paths = [p for s in g for t in g if s != t for p in nx.all_simple_paths(g, s, t)]
    best = max(len(p) for p in paths)
    return [p for p in paths if len(p) == best]


def test_counts_match_brute_force_on_random_dags() -> None:
    rng = random.Random(1721)
    names = [f"m{i}" for i in range(7)]
    checked = multi = 0
    for _ in range(150):
        edges = [e for e in combinations(names, 2) if rng.random() < 0.3]
        if not edges:
            continue
        g = _graph(*edges)
        chain, paths = _chain(g), _longest_paths(g)
        depth = len(paths[0]) - 1
        assert chain.depth == depth
        assert chain.ties == len(paths)
        assert [m for s in chain.steps for m in s.modules] in paths
        checked += 1
        multi += len(paths) > 1
    assert checked > 100 and multi > 20


def test_the_text_states_facts_for_each_shape() -> None:
    fan = "\n".join(_depth_chain_lines(_chain(_fan(11))))
    assert "12 chains" not in fan
    assert "# longest chain: 2 links, one of 11 chains that long; " in fan
    assert "it does not start in a test, and none of them does" in fan

    g = _graph(("a", "p"), ("p", "q"), ("q", "p"), ("q", "z"), ("p", "z"))
    cycle = "\n".join(_depth_chain_lines(_chain(g)))
    assert "the only chain that long; it does not start in a test\n" in cycle
    assert "#   -> cycle of 2 modules (p, q)\n" in cycle
    assert "#   -> z  (1 of 2 imports joining these steps)" in cycle
    assert cycle.endswith("#   -> z  (1 of 2 imports joining these steps)")


def test_the_text_counts_the_tied_chains_that_start_in_a_test() -> None:
    paths = {"x": "tests/test_x.py", "a": "pkg/a.py"}
    text = "\n".join(_depth_chain_lines(_chain(_graph(("a", "b"), ("x", "b"), paths=paths))))

    assert "it does not start in a test (1 of the 2 do)" in text


def test_the_text_says_every_chain_starts_in_a_test() -> None:
    paths = {"a": "tests/test_a.py", "x": "tests/test_x.py"}
    text = "\n".join(_depth_chain_lines(_chain(_graph(("a", "b"), ("x", "b"), paths=paths))))

    assert "it starts in a test, as does every one of them" in text


# --- the three surfaces ---------------------------------------------------------


def _write(root: Path, files: dict[str, str]) -> None:
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)


def _project(root: Path) -> None:
    _write(
        root,
        {
            "pkg/__init__.py": "",
            "pkg/a.py": "from pkg.b import f\n",
            "pkg/b.py": "from pkg.c import g\n\ndef f(): ...\n",
            "pkg/c.py": "def g(): ...\n",
        },
    )


def _commit(root: Path) -> None:
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "base"]):
        config = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", "-C", str(root), *config, *args], check=True)


def _cli(*args: str) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def test_score_reports_the_chain_on_all_three_surfaces(tmp_path: Path) -> None:
    _project(tmp_path)

    text = _cli("score", str(tmp_path))
    as_json = json.loads(_cli("score", str(tmp_path), "--format", "json"))["depth_chain"]
    wire = mcp_runs.run_score(
        tmp_path, internal_only=True, record=False, strict=False, strict_tolerance=0.0
    ).model_dump(mode="json")["depth_chain"]

    assert "# longest chain: 2 links, the only chain that long" in text
    assert "#   -> pkg.c  [names: g]" in text
    assert as_json == wire
    assert wire["depth"] == 2
    assert wire["ties"] == 1
    assert wire["hops"][1] == {
        "link": {"source": "pkg.b", "target": "pkg.c", "lines": [1], "names": ["g"]},
        "imports": 1,
    }
    assert set(wire) == {
        "depth",
        "ties",
        "test_rooted",
        "test_rooted_ties",
        "steps",
        "hops",
        "steps_omitted",
        "hops_omitted",
    }


def test_score_at_depth_zero_reports_no_chain(tmp_path: Path) -> None:
    _write(tmp_path, {"pkg/__init__.py": "", "pkg/a.py": ""})

    assert "longest chain" not in _cli("score", str(tmp_path))
    assert json.loads(_cli("score", str(tmp_path), "--format", "json"))["depth_chain"] is None


def test_score_comparison_carries_the_current_chain(tmp_path: Path) -> None:
    _project(tmp_path)
    _commit(tmp_path)

    args = ("score", str(tmp_path), "--compare-to", "HEAD", "--format", "json")
    as_json = json.loads(_cli(*args))["depth_chain"]
    wire = mcp_runs.run_score_comparison(tmp_path, "HEAD").model_dump(mode="json")["depth_chain"]

    assert as_json == wire
    assert wire["depth"] == 2


def _diffs(root: Path) -> tuple[str, dict | None, dict | None]:
    text = _cli("diff", str(root))
    as_json = json.loads(_cli("diff", str(root), "--format", "json"))["depth_chain"]
    wire = mcp_runs.run_diff(root).model_dump(mode="json")["depth_chain"]
    return text, as_json, wire


def test_diff_reports_the_chain_when_depth_moves_and_not_otherwise(tmp_path: Path) -> None:
    _project(tmp_path)
    _cli("snapshot", str(tmp_path))

    text, as_json, wire = _diffs(tmp_path)
    assert "longest chain" not in text
    assert as_json is None and wire is None

    # A second importer of c moves the score and leaves the depth at 2.
    _write(tmp_path, {"pkg/e.py": "from pkg.c import g\n"})
    _, as_json, wire = _diffs(tmp_path)
    assert as_json is None and wire is None

    _write(tmp_path, {"pkg/c.py": "import pkg.d\n\ndef g(): ...\n", "pkg/d.py": ""})
    text, as_json, wire = _diffs(tmp_path)
    assert "# longest chain: 3 links" in text
    assert wire is not None
    assert as_json == wire
    assert wire["depth"] == 3


def test_diff_since_a_ref_reports_the_chain(tmp_path: Path) -> None:
    _project(tmp_path)
    _commit(tmp_path)
    _write(tmp_path, {"pkg/c.py": "import pkg.d\n\ndef g(): ...\n", "pkg/d.py": ""})

    wire = mcp_runs.run_diff(tmp_path, since="HEAD").model_dump(mode="json")

    assert wire["depth_chain"]["depth"] == 3


def test_diff_against_a_findings_only_baseline_has_no_chain(tmp_path: Path) -> None:
    _project(tmp_path)
    out = tmp_path / "base.json"
    _cli("snapshot", str(tmp_path), "--findings-only", "--out", str(out))
    _write(tmp_path, {"pkg/c.py": "import pkg.d\n\ndef g(): ...\n", "pkg/d.py": ""})

    report = mcp_runs.run_diff(tmp_path, baseline="base.json").model_dump(mode="json")

    assert report["depth_chain"] is None
