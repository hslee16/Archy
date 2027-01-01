"""Impact, DSM summary and depth chain are bounded over MCP and say so (#1970)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.depth_chain import ChainHop, ChainLink, ChainStep, DepthChain
from archy.dsm_models import DSMGroupSummary, DSMSummary, GroupBy
from archy.mcp import create_server
from tests.mcp_helpers import call_tool


def _fan(root: Path, importers: int) -> Path:
    """`importers` modules that all import `pkg.core`."""
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "core.py").write_text("")
    for i in range(importers):
        (root / "pkg" / f"m{i:03}.py").write_text("from pkg import core\n")
    return root


def _line(root: Path, size: int) -> Path:
    """`size` modules, each importing the next."""
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    for i in range(size):
        code = f"from pkg import m{i + 1:02}\n" if i + 1 < size else ""
        (root / "pkg" / f"m{i:02}.py").write_text(code)
    return root


def _call(root: Path, tool: str, **arguments: object) -> dict:
    _content, wire = call_tool(create_server(), tool, {"path": str(root)} | arguments)
    assert wire is not None
    return wire.get("result", wire)


@pytest.mark.parametrize(
    ("asked", "listed", "omitted"),
    [({}, 100, 20), ({"max_impacted": 5}, 5, 115), ({"max_impacted": -1}, 120, 0)],
)
def test_impacted_is_listed_in_part_and_counted(
    tmp_path: Path, asked: dict, listed: int, omitted: int
):
    report = _call(_fan(tmp_path, 120), "archy_impact", files=["pkg/core.py"], **asked)

    assert (len(report["impacted"]), report["impacted_omitted"]) == (listed, omitted)
    assert "uncut" not in report


def test_max_impacted_of_zero_is_refused(tmp_path: Path):
    with pytest.raises(Exception, match="max_impacted must be negative"):
        _call(_fan(tmp_path, 1), "archy_impact", files=["pkg/core.py"], max_impacted=0)


def test_max_impacted_is_refused_where_nothing_reads_it(tmp_path: Path):
    with pytest.raises(Exception, match="max_impacted"):
        _call(
            _fan(tmp_path, 1),
            "archy_impact",
            files=["pkg/core.py"],
            mode="affected",
            max_impacted=5,
        )


def test_the_cli_lists_every_impacted_module(tmp_path: Path):
    root = _fan(tmp_path, 120)
    args = ["impact", str(root), "--file", str(root / "pkg" / "core.py"), "--format", "json"]

    report = json.loads(CliRunner().invoke(main, args).stdout)

    assert len(report["impacted"]) == 120


def _groups(*sizes: int) -> tuple[DSMGroupSummary, ...]:
    return tuple(DSMGroupSummary(label=f"g{i}", size=n) for i, n in enumerate(sizes))


def _summary(group_by: GroupBy, groups: tuple[DSMGroupSummary, ...]) -> DSMSummary:
    return DSMSummary(
        group_by=group_by,
        weight="imports",
        module_count=sum(g.size for g in groups),
        cell_count=0,
        group_count=len(groups),
        groups=groups,
        back_edge_count=0,
        back_edges=(),
        cross_group_edge_count=0,
    )


def test_communities_of_one_are_counted_and_the_largest_groups_kept():
    cut = _summary("community", _groups(1, 2, *[3] * 50, 1)).shortened()

    assert (cut.singleton_groups, cut.groups_omitted, cut.group_count) == (2, 1, 53)
    # The group of two is the smallest, so it is the one left out; order stays.
    assert [g.label for g in cut.groups] == [f"g{i}" for i in range(2, 52)]


def test_a_layer_of_one_keeps_its_row():
    cut = _summary("layer", _groups(1, 2)).shortened()

    assert (len(cut.groups), cut.singleton_groups) == (2, 0)


def test_a_long_chain_lists_its_start_and_counts_the_rest(tmp_path: Path):
    chain = _call(_line(tmp_path, 40), "archy_score")["depth_chain"]

    assert chain["depth"] == 39
    assert (len(chain["steps"]), chain["steps_omitted"]) == (30, 10)
    assert (len(chain["hops"]), chain["hops_omitted"]) == (29, 10)


def test_a_collapsed_cycle_lists_some_members_and_counts_the_rest():
    names = tuple(f"m{i:02}" for i in range(25))
    chain = DepthChain(
        depth=1,
        ties=1,
        test_rooted=False,
        test_rooted_ties=0,
        steps=(ChainStep(modules=names, size=25), ChainStep(modules=("z",))),
        hops=(ChainHop(link=ChainLink(source="m00", target="z")),),
    )

    first = chain.shortened().model_dump()["steps"][0]

    assert (len(first["modules"]), first["modules_omitted"], first["size"]) == (10, 15, 25)
