"""A cycle row is bounded over MCP and says what it left out (#1969)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.cycles import Cycle
from archy.diff_models import CycleSetDiff
from archy.mcp import create_server
from archy.ratchet import GrownCycle
from tests.mcp_helpers import call_tool


def _ring(root: Path, size: int) -> Path:
    """`size` modules, each importing the next, so `size` edges in one cycle."""
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    for i in range(size):
        (root / "pkg" / f"m{i:02}.py").write_text(f"from pkg import m{(i + 1) % size:02}\n")
    return root


def _call(root: Path, tool: str, **arguments: object) -> dict:
    _content, wire = call_tool(create_server(), tool, {"path": str(root)} | arguments)
    assert wire is not None
    return wire.get("result", wire)


def _counts(row: dict) -> tuple[int, int, int, int, int, int]:
    return (
        row["size"],
        row["edge_count"],
        len(row["modules"]),
        len(row["edges"]),
        row["modules_omitted"],
        row["edges_omitted"],
    )


def test_a_long_cycle_is_listed_in_part_and_counted_whole(tmp_path: Path):
    (row,) = _call(_ring(tmp_path, 30), "archy_cycles")["cycles"]

    assert _counts(row) == (30, 30, 25, 20, 5, 10)
    assert "uncut" not in row


def test_full_lists_everything(tmp_path: Path):
    (row,) = _call(_ring(tmp_path, 30), "archy_cycles", response_format="full")["cycles"]

    assert _counts(row) == (30, 30, 30, 30, 0, 0)


def test_snapshot_sends_the_short_row_and_saves_the_whole_one(tmp_path: Path):
    root = _ring(tmp_path, 30)

    (row,) = _call(root, "archy_snapshot")["cycles"]

    assert _counts(row) == (30, 30, 25, 20, 5, 10)
    (saved,) = json.loads((root / ".archy" / "baseline.json").read_text())["cycles"]
    assert (len(saved["modules"]), len(saved["edges"])) == (30, 30)


@pytest.mark.parametrize("tool", ["archy_diff", "archy_simulate"])
def test_a_changed_cycle_is_listed_in_part_too(tmp_path: Path, tool: str):
    root = _ring(tmp_path, 30)
    closing = root / "pkg" / "m29.py"
    closing.write_text("")
    if tool == "archy_diff":
        _call(root, "archy_snapshot")
        closing.write_text("from pkg import m00\n")
        arguments = {}
    else:
        arguments = {"add": [{"from": "pkg.m29", "to": "pkg.m00"}]}

    (row,) = _call(root, tool, **arguments)["cycles"]["added"]

    assert _counts(row) == (30, 30, 25, 20, 5, 10)


def test_the_cli_lists_the_whole_cycle_and_counts_it(tmp_path: Path):
    root = _ring(tmp_path, 30)

    out = CliRunner().invoke(main, ["cycles", str(root), "--format", "json"]).stdout

    (row,) = json.loads(out)
    assert _counts(row) == (30, 30, 30, 30, 0, 0)


def test_strict_and_summary_lists_are_cut_too(tmp_path: Path):
    root = _ring(tmp_path, 30)
    closing = root / "pkg" / "m29.py"
    closing.write_text("")
    _call(root, "archy_snapshot")
    closing.write_text("from pkg import m00\n")

    (root / "base.json").write_bytes((root / ".archy" / "baseline.json").read_bytes())

    report = _call(root, "archy_diff", strict=True, baseline="base.json")

    (finding,) = report["strict"]["findings"]
    assert (len(finding["modules"]), finding["modules_omitted"]) == (25, 5)
    # Every edge of this cycle is new: no baseline cycle holds any of them.
    assert (len(finding["edges"]), finding["edges_omitted"]) == (20, 10)
    assert report["strict"]["passed"] is False
    (item,) = [i for i in report["summary"]["top_regressions"] if i["kind"] == "cycle_added"]
    assert (len(item["modules"]), item["modules_omitted"]) == (25, 5)


def test_a_simulated_summary_is_cut_too(tmp_path: Path):
    root = _ring(tmp_path, 30)
    (root / "pkg" / "m29.py").write_text("")

    report = _call(root, "archy_simulate", add=[{"from": "pkg.m29", "to": "pkg.m00"}])

    (item,) = [i for i in report["summary"]["top_regressions"] if i["kind"] == "cycle_added"]
    assert (len(item["modules"]), item["modules_omitted"]) == (25, 5)


@pytest.mark.parametrize(
    "field", ["added", "resolved", "grown", "became_import_time", "became_deferred"]
)
def test_every_list_of_changed_cycles_is_cut(field: str):
    cycle = Cycle(modules=tuple(f"m{i:02}" for i in range(30)), edges=())
    names = ("added", "resolved", "grown", "became_import_time", "became_deferred")
    empty = CycleSetDiff(**dict.fromkeys(names, ()))

    changed = empty.model_copy(update={field: (cycle,)})
    (row,) = getattr(changed.shortened(), field)

    assert (len(row.modules), row.modules_omitted) == (25, 5)


def test_a_grown_cycle_is_cut_and_counts_both_lists():
    names = tuple(f"m{i:02}" for i in range(60))
    grown = GrownCycle(modules=names, new_modules=names[:28], baseline_size=32)

    row = grown.shortened().model_dump()

    assert grown.shortened().detail == grown.detail
    assert "28 module(s)" in grown.detail and "(60 modules;" in grown.detail

    assert (len(row["modules"]), row["modules_omitted"]) == (25, 35)
    assert (len(row["new_modules"]), row["new_modules_omitted"]) == (25, 3)
