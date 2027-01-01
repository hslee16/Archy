"""`names` on import edges (#1720): what each statement shape gives, and every surface."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.diff import DiffReport
from archy.graph import build_graph
from archy.index import build_graph_cached
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from archy.mcp_runs_check import run_check, run_cycles
from archy.mcp_runs_diff import run_diff
from archy.mcp_runs_graph import run_graph, run_graph_focus
from archy.parse_models import format_names
from tests.mcp_helpers import call_tool


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    return root


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return _write(
        tmp_path,
        {
            "pkg/__init__.py": "from pkg.mid import Foo as Public\n",
            "pkg/mid/__init__.py": "from pkg.mid.impl import Bar as Foo\n",
            "pkg/mid/impl.py": "class Bar: pass\nA = B = C = 1\n",
            "pkg/sub.py": "def f(): pass\n",
            "pkg/named.py": "from pkg.mid.impl import B, A as renamed\n",
            "pkg/relative.py": "from .mid.impl import A\n",
            "pkg/reexported.py": "from pkg import Public\n",
            "pkg/submodule.py": "from pkg import sub\n",
            "pkg/plain.py": "import pkg.sub\n",
            "pkg/starred.py": "from pkg.mid.impl import *\n",
            "pkg/relative_star.py": "from .mid.impl import *\n",
            "pkg/mixed.py": "from pkg.mid.impl import A\nimport pkg.mid.impl\n",
            "pkg/mixed_after.py": "import pkg.mid.impl\nfrom pkg.mid.impl import A\n",
            "pkg/twice.py": (
                "from typing import TYPE_CHECKING\n"
                "from pkg.mid.impl import C, A\n"
                "if TYPE_CHECKING:\n"
                "    from pkg.mid.impl import B, A\n"
            ),
            "pkg/dynamic.py": (
                "import importlib\n"
                "from pkg.mid.impl import A\n"
                "importlib.import_module('pkg.mid.impl')\n"
            ),
            "pkg/both.py": "from pkg.mid import impl, Foo\n",
            "pkg/outside.py": "from os.path import join\nfrom collections import abc, deque\n",
            "pkg/unbuilt.py": "from pkg.mid.generated import x\n",
            "pkg/calls.py": "import pkg\npkg.sub.f()\n",
        },
    )


@pytest.mark.parametrize(
    ("source", "target", "names"),
    [
        ("pkg.named", "pkg.mid.impl", ("A", "B")),
        ("pkg.relative", "pkg.mid.impl", ("A",)),
        # Two re-export hops with an alias at each: the name the target defines.
        ("pkg.reexported", "pkg.mid.impl", ("Bar",)),
        ("pkg.submodule", "pkg.sub", None),
        ("pkg.plain", "pkg.sub", None),
        ("pkg.starred", "pkg.mid.impl", None),
        ("pkg.relative_star", "pkg.mid.impl", None),
        ("pkg.mixed", "pkg.mid.impl", None),
        ("pkg.mixed_after", "pkg.mid.impl", None),
        ("pkg.twice", "pkg.mid.impl", ("A", "B", "C")),
        ("pkg.dynamic", "pkg.mid.impl", None),
        ("pkg.both", "pkg.mid.impl", None),
        ("pkg.outside", "os", ("path.join",)),
        ("pkg.outside", "collections", ("abc", "deque")),
        ("pkg.calls", "pkg.sub", None),
    ],
)
def test_names_on_an_edge(project: Path, source: str, target: str, names) -> None:
    edges = build_graph(project).edges
    assert edges[source, target]["names"] == names


def test_the_cache_backed_graph_carries_the_same_names(project: Path) -> None:
    cold = {(u, v): d["names"] for u, v, d in build_graph(project).edges(data=True)}
    for _ in range(2):  # the second build reads every parse from the cache
        warm = build_graph_cached(project)
        assert {(u, v): d["names"] for u, v, d in warm.edges(data=True)} == cold


def test_format_names_lists_eight_and_counts_the_rest() -> None:
    assert format_names(None) == ""
    assert format_names(("a", "b")) == "  [names: a, b]"
    assert format_names(tuple("abcdefgh")) == "  [names: a, b, c, d, e, f, g, h]"
    assert format_names(tuple("abcdefghi")) == "  [names: a, b, c, d, e, f, g, h, +1 more]"
    assert format_names(tuple("abcdefghij")) == "  [names: a, b, c, d, e, f, g, h, +2 more]"


def _cli(*args: str) -> str:
    return CliRunner().invoke(main, list(args)).output


def test_graph_shows_names_in_text_json_and_mcp(project: Path) -> None:
    text = _cli("graph", str(project), "--format", "text")
    assert "pkg.named\n  -> [int] pkg.mid.impl  [names: A, B]" in text
    assert "pkg.plain\n  -> [int] pkg.sub\n" in text

    edges = json.loads(_cli("graph", str(project), "--format", "json"))["edges"]
    by_pair = {(e["source"], e["target"]): e["names"] for e in edges}
    assert by_pair["pkg.named", "pkg.mid.impl"] == ["A", "B"]
    assert by_pair["pkg.plain", "pkg.sub"] is None

    focused = _graph_over_mcp(project, ["pkg.named", "pkg.plain"], include_names=True)
    sent = {(e["source"], e["target"]): e["names"] for e in focused["edges"]}
    assert sent["pkg.named", "pkg.mid.impl"] == ["A", "B"]
    # A statement that hides its names sends null, not an absent key.
    assert sent["pkg.plain", "pkg.sub"] is None


@pytest.mark.parametrize(
    ("focus", "include_names"),
    [
        (["pkg.named"], False),
        (None, False),
    ],
    ids=["focus", "full dump"],
)
def test_the_graph_leaves_the_names_key_out(
    project: Path, focus: list[str] | None, include_names: bool
) -> None:
    # Left out, not null: a null would say the names are unknown.
    payload = _graph_over_mcp(project, focus, include_names=include_names)
    assert payload["edges"]
    assert all("names" not in edge for edge in payload["edges"])


@pytest.mark.parametrize("include_names", [False, True])
def test_the_registered_tool_passes_include_names_through(
    project: Path, include_names: bool
) -> None:
    arguments: dict[str, object] = {"path": str(project), "focus": ["pkg.named"]}
    if include_names:
        arguments["include_names"] = True
    _content, wire = call_tool(create_server(), "archy_graph", arguments)
    assert wire is not None
    # A union return type is sent under `result`.
    edges = wire["result"]["edges"]
    assert edges
    assert all(("names" in edge) is include_names for edge in edges)


def test_the_full_dump_carries_the_names_when_asked(project: Path) -> None:
    """`include_names` used to do nothing here, and nothing said so (#1811)."""
    arguments = {"path": str(project), "response_format": "full", "include_names": True}
    _content, wire = call_tool(create_server(), "archy_graph", arguments)
    assert wire is not None
    sent = {(e["source"], e["target"]): e["names"] for e in wire["result"]["edges"]}
    assert sent["pkg.named", "pkg.mid.impl"] == ["A", "B"]
    # A statement that hides its names sends null, not an absent key.
    assert sent["pkg.plain", "pkg.sub"] is None


SUMMARY_HAS_NO_EDGES = (
    "include_names adds names to edges, and the summary lists no edges. "
    "Pass focus=[...] or response_format='full' to get them, or drop include_names."
)


def test_the_summary_refuses_include_names(project: Path, monkeypatch) -> None:
    """It has no edges to put names on; ignoring the argument would read as none found.
    The refusal comes before the scan: a call that cannot be answered costs nothing."""

    def scanned(*args, **kwargs):
        pytest.fail("the project was scanned before the refusal")

    monkeypatch.setattr("archy.mcp_runs_graph._load_graph", scanned)
    with pytest.raises(ValueError, match="include_names") as direct:
        run_graph(
            project,
            response_format="summary",
            internal_only=True,
            max_nodes=500,
            top_n=20,
            include_names=True,
        )
    assert str(direct.value) == SUMMARY_HAS_NO_EDGES

    with pytest.raises(ToolError) as caught:
        call_tool(create_server(), "archy_graph", {"path": str(project), "include_names": True})
    assert str(caught.value).removeprefix("Error executing tool archy_graph: ") == (
        SUMMARY_HAS_NO_EDGES
    )


def test_the_summary_without_the_argument_is_unchanged(project: Path) -> None:
    _content, wire = call_tool(create_server(), "archy_graph", {"path": str(project)})
    assert wire is not None
    assert wire["result"]["module_count"] > 0


def test_include_names_is_off_unless_asked_for(project: Path) -> None:
    focused = run_graph_focus(
        project, modules=["pkg.named"], depth=1, direction="both", internal_only=True
    )
    routed = run_graph(
        project,
        response_format="summary",
        focus=["pkg.named"],
        direction="both",
        internal_only=True,
        max_nodes=500,
        top_n=20,
    )
    for payload in (focused, routed):
        edges = payload.model_dump(mode="json")["edges"]
        assert edges
        assert all("names" not in edge for edge in edges)


def test_a_focus_that_matches_nothing_takes_include_names(project: Path) -> None:
    payload = _graph_over_mcp(project, ["pkg.nothing"], include_names=True)
    assert payload["unresolved"] == ["pkg.nothing"]
    assert payload["edges"] == []


def _graph_over_mcp(project: Path, focus: list[str] | None, *, include_names: bool) -> dict:
    """What `archy_graph` sends for the full dump, or for `focus`."""
    return run_graph(
        project,
        response_format="full",
        focus=focus,
        # The dump does not read `depth`, so it has to be left at its default (#1964).
        depth=1 if focus else 2,
        direction="both",
        internal_only=True,
        max_nodes=500,
        top_n=20,
        include_names=include_names,
    ).model_dump(mode="json")


@pytest.fixture
def violating(tmp_path: Path) -> Path:
    """`low` imports `high` by name (forbidden), and the two form a cycle."""
    return _write(
        tmp_path,
        {
            "archy.yaml": (
                "layers:\n"
                "  low: {modules: [app.low]}\n"
                "  high: {modules: [app.high]}\n"
                "forbid:\n  - {from: low, to: high}\n"
                "sdp:\n  enabled: true\n"
            ),
            "app/__init__.py": "",
            "app/low.py": "from app.high import H\nL = 1\n",
            "app/high.py": "from app.low import L\nfrom app.other import O\nH = 1\n",
            "app/other.py": "O = 1\n",
            "app/user.py": "from app.high import H\n",
        },
    )


def test_check_violations_carry_names(violating: Path) -> None:
    root = str(violating)
    assert "app.low -> app.high  (line: 1)  [names: H]" in _cli("check", root)
    payload = json.loads(_cli("check", root, "--format", "json"))
    assert payload["violations"][0]["names"] == ["H"]
    sent = run_check(violating, config_path=None).model_dump(mode="json")
    assert sent["violations"][0]["names"] == ["H"]


def test_sdp_violations_carry_names(tmp_path: Path) -> None:
    root = _write(
        tmp_path,
        {
            # `stable` has two dependents and imports `volatile`, which only fans out.
            "archy.yaml": (
                "layers:\n  all: {modules: [app.stable, app.volatile]}\nsdp:\n  enabled: true\n"
            ),
            "app/__init__.py": "",
            "app/stable.py": "from app.volatile import V\n",
            "app/volatile.py": "import app.d1\nimport app.d2\nimport app.d3\nV = 1\n",
            "app/d1.py": "",
            "app/d2.py": "",
            "app/d3.py": "",
            "app/u1.py": "import app.stable\n",
            "app/u2.py": "import app.stable\n",
        },
    )
    assert "[names: V]" in _cli("check", str(root))
    payload = json.loads(_cli("check", str(root), "--format", "json"))
    assert payload["sdp_violations"][0]["names"] == ["V"]
    sent = run_check(root, config_path=None).model_dump(mode="json")
    assert sent["sdp_violations"][0]["names"] == ["V"]


def test_cycle_edges_carry_names(violating: Path) -> None:
    text = _cli("cycles", str(violating))
    assert "app.high -> app.low  (line: 1)  [names: L]" in text
    payload = json.loads(_cli("cycles", str(violating), "--format", "json"))
    edges = payload[0]["edges"]
    assert [e["names"] for e in edges] == [["L"], ["H"]]
    found = run_cycles(violating, min_size=2, internal_only=True).cycles
    (cycle,) = found
    assert [e["names"] for e in cycle.model_dump(mode="json")["edges"]] == [["L"], ["H"]]


def test_a_baseline_without_names_reads_as_unchanged(violating: Path) -> None:
    baseline = violating / "baseline.json"
    _cli("snapshot", str(violating), "--out", str(baseline))
    # Snapshots do not record names, so one written before them is the same file.
    assert '"names"' not in baseline.read_text()

    report = run_diff(violating, baseline=str(baseline))
    assert isinstance(report, DiffReport)
    assert not report.violations.added and not report.violations.resolved
    assert not report.sdp_violations.added and not report.cycles.added

    result = CliRunner().invoke(
        main, ["diff", str(violating), "--baseline", str(baseline), "--strict"]
    )
    assert result.exit_code == 0, result.output


def test_new_findings_in_a_diff_carry_names(violating: Path) -> None:
    low = violating / "app/low.py"
    low.write_text("L = 1\n")
    baseline = violating / "baseline.json"
    _cli("snapshot", str(violating), "--out", str(baseline))
    low.write_text("from app.high import H\nL = 1\n")

    root, against = str(violating), str(baseline)
    text = _cli("diff", root, "--baseline", against)
    assert "app.low -> app.high  (low -> high)  [names: H]" in text
    payload = json.loads(_cli("diff", root, "--baseline", against, "--format", "json"))
    assert payload["violations"]["added"][0]["names"] == ["H"]
    sent = run_diff(violating, baseline=against).model_dump(mode="json")
    assert sent["violations"]["added"][0]["names"] == ["H"]
    assert sent["cycles"]["added"][0]["edges"][1]["names"] == ["H"]
    # The strict verdict's findings locate edges; each says what it carries, both
    # for the forbidden edge and for the edges of the cycle it closed.
    strict_text = _cli("diff", root, "--baseline", against, "--strict")
    # Once in the cycle's finding and once in the violation's.
    assert strict_text.count("app/low.py:1  [names: H]") == 2
    assert strict_text.count("app/high.py:1  [names: L]") == 1
    strict = run_diff(violating, baseline=against, strict=True).model_dump(mode="json")
    found = [[(e["source"], e["names"]) for e in f["edges"]] for f in strict["strict"]["findings"]]
    assert sorted(found) == [[("app.high", ["L"]), ("app.low", ["H"])], [("app.low", ["H"])]]


def test_a_new_sdp_violation_in_a_diff_carries_names(tmp_path: Path) -> None:
    root = _write(
        tmp_path,
        {
            "archy.yaml": (
                "layers:\n  all: {modules: [app.stable, app.volatile]}\nsdp:\n  enabled: true\n"
            ),
            "app/__init__.py": "",
            "app/stable.py": "",
            "app/volatile.py": "import app.d1\nimport app.d2\nimport app.d3\nV = 1\n",
            "app/d1.py": "",
            "app/d2.py": "",
            "app/d3.py": "",
            "app/u1.py": "import app.stable\n",
            "app/u2.py": "import app.stable\n",
        },
    )
    baseline = str(root / "baseline.json")
    _cli("snapshot", str(root), "--out", baseline)
    (root / "app/stable.py").write_text("from app.volatile import V\n")

    assert "[names: V]" in _cli("diff", str(root), "--baseline", baseline)
    payload = json.loads(_cli("diff", str(root), "--baseline", baseline, "--format", "json"))
    assert payload["sdp_violations"]["added"][0]["names"] == ["V"]
