"""A DSM diff names its edges, so no surface needs the ordering to read it (#1214).

`added`, `removed`, `weight_changed` and `new_back_edges` hold `(row, col)` cells:
`added` indexes `after.ordering` and `removed` indexes `before.ordering`, which
the JSON and MCP payloads do not carry. The named twins resolve each against its
own ordering. The orderings below are written so that a row index means a
different module on each side; resolving against the wrong one goes red.
"""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy.cli import main
from archy.dsm import DSM, DSMCell, DSMGroup, diff_dsm
from archy.mcp_runs import run_dsm


def _dsm(ordering: tuple[str, ...], cells: list[tuple[int, int, float]]) -> DSM:
    return DSM(
        ordering=ordering,
        groups=(DSMGroup(label="all", members=ordering),),
        cells=tuple(DSMCell(row=r, col=c, weight=w) for r, c, w in cells),
        group_by="topological",
        weight="imports",
    )


def _before_after() -> tuple[DSM, DSM]:
    """before: a->b, b->c, c->d. after (reordered d, c, b, a): d->a, b->c at weight 3, c->d."""
    before = _dsm(("a", "b", "c", "d"), [(0, 1, 1.0), (1, 2, 1.0), (2, 3, 1.0)])
    after = _dsm(("d", "c", "b", "a"), [(2, 1, 3.0), (1, 0, 1.0), (0, 3, 1.0)])
    return before, after


def test_every_changed_edge_is_named_against_its_own_ordering():
    before, after = _before_after()
    diff = diff_dsm(before, after)
    assert [(e.source, e.target) for e in diff.removed_edges] == [("a", "b")]
    assert [(e.source, e.target) for e in diff.added_edges] == [("d", "a")]
    changed = diff.weight_changed_edges
    assert [(e.source, e.target, e.weight, e.previous_weight) for e in changed] == [
        ("b", "c", 3.0, 1.0)
    ]
    # the fixture must make a position mean different modules on the two sides
    removed = diff.removed[0]
    assert before.ordering[removed.row] != after.ordering[removed.row]


def test_cycle_closing_edges_name_what_new_back_edges_index():
    before = _dsm(("a", "b"), [(0, 1, 1.0)])
    after = _dsm(("b", "a"), [(1, 0, 1.0), (0, 1, 1.0)])
    diff = diff_dsm(before, after)
    assert [(e.source, e.target) for e in diff.cycle_closing_edges] == [("b", "a")]
    assert len(diff.new_back_edges) == len(diff.cycle_closing_edges) == 1


def test_cli_json_and_mcp_carry_the_names(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "a.py").write_text("X = 1\n", encoding="utf-8")
    (pkg / "b.py").write_text("Y = 1\n", encoding="utf-8")
    baseline = tmp_path / "before.json"
    result = CliRunner().invoke(main, ["dsm", str(tmp_path), "--format", "json"])
    baseline.write_text(result.output, encoding="utf-8")
    (pkg / "b.py").write_text("from pkg import a\n", encoding="utf-8")

    out = CliRunner().invoke(
        main, ["dsm", str(tmp_path), "--diff", str(baseline), "--format", "json"]
    )
    assert out.exit_code == 0, out.output
    assert json.loads(out.output)["added_edges"] == [
        {"source": "pkg.b", "target": "pkg.a", "weight": 1.0, "previous_weight": None}
    ]
    wired = run_dsm(
        tmp_path,
        response_format="summary",
        group_by="topological",
        weight="imports",
        focus=None,
        focus_depth=1,
        package=None,
        baseline_path=str(baseline),
    )
    assert wired.model_dump()["added_edges"][0]["source"] == "pkg.b"
