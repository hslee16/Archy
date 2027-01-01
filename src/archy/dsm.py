"""Design Structure Matrix (DSM): builder, renderers, and diff.

A DSM is the canonical industrial view of system coupling (Steward 1981,
Eppinger & Browning, MacCormack 2006): nodes go on both axes in a chosen
order, and the cell at (row=source, col=target) is non-empty when the
source depends on the target. Reading positionally exposes properties
that any single scalar would hide: back-edges sit below the diagonal in
topological orderings, community structure becomes block-diagonal under
community grouping, and layer violations are off-block entries under
layer grouping.

archy ships DSM as a visualization-only output (no axis, no diagnostic
scalar) per `docs/research/DSM_EMPIRICS.md`. The intended consumer is an LLM
coding agent that reads the matrix as structured context, not a human
browsing a dashboard.

archy:owns        build_dsm, summarize_dsm
archy:mirrored-by build_dsm -> archy.cli_graph, archy.mcp_runs_graph, archy.simulate,
                  bench.simulate_match, summarize_dsm -> archy.mcp_runs_graph,
                  archy.render
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

import networkx as nx

from archy.dsm_diff import diff_dsm
from archy.dsm_grouping import GROUPERS, group_by_topological
from archy.dsm_io import dsm_from_dict, read_dsm, render_json, write_dsm
from archy.dsm_models import (
    DSM,
    DSMCell,
    DSMDiff,
    DSMEdgeName,
    DSMGroup,
    DSMGroupSummary,
    DSMSummary,
    GroupBy,
    Weight,
)
from archy.dsm_render import render_ascii, render_diff_text
from archy.dsm_scope import DsmScope, narrow_to_scope
from archy.scan_caveats import scan_caveats

# Cell-count ceiling for a full-mode DSM dump. Mirrors archy_graph's
# max_nodes guard: above this, the full matrix is refused with a pointer to
# the concise summary / focus / package escape hatches rather than dumping
# thousands of cells into the agent's context.
DEFAULT_MAX_DSM_CELLS = 2000

__all__ = [
    "DSM",
    "SUMMARY_BACK_EDGE_SAMPLE",
    "DSMCell",
    "DSMDiff",
    "DSMEdgeName",
    "DSMGroup",
    "DSMGroupSummary",
    "DSMSummary",
    "GroupBy",
    "Weight",
    "build_dsm",
    "diff_dsm",
    "dsm_from_dict",
    "read_dsm",
    "render_ascii",
    "render_diff_text",
    "render_json",
    "summarize_dsm",
    "write_dsm",
]

# Cap on the back-edge sample surfaced in a DSMSummary. Back-edge *count* is
# always exact; this only bounds the (source, target) name pairs listed, since
# a deeply tangled graph could otherwise reintroduce an unbounded payload.
SUMMARY_BACK_EDGE_SAMPLE = 10


def summarize_dsm(dsm: DSM) -> DSMSummary:
    """Project a built `DSM` into its compact `DSMSummary` (no full cells).

    Pure function of the DSM: `build_dsm` and the CLI are untouched. Group
    membership is read positionally from `ordering` (groups are contiguous
    slices), so a cell crosses groups when its row and col fall in different
    blocks.
    """
    group_of: dict[int, int] = {}
    offset = 0
    for gi, g in enumerate(dsm.groups):
        for pos in range(offset, offset + len(g.members)):
            group_of[pos] = gi
        offset += len(g.members)

    rank = _dependency_rank(dsm)
    # Sorted by module name: the set is the same in every grouping, but the
    # ranks of independent cycles are not, so every grouping lists one sample.
    back_edges = sorted(
        (c for c in dsm.cells if rank[c.row] > rank[c.col]),
        key=lambda c: (dsm.ordering[c.row], dsm.ordering[c.col]),
    )
    cross_group = sum(1 for c in dsm.cells if group_of.get(c.row) != group_of.get(c.col))

    return DSMSummary(
        group_by=dsm.group_by,
        weight=dsm.weight,
        module_count=len(dsm.ordering),
        cell_count=len(dsm.cells),
        group_count=len(dsm.groups),
        groups=tuple(DSMGroupSummary(label=g.label, size=len(g.members)) for g in dsm.groups),
        back_edge_count=len(back_edges),
        back_edges=tuple(
            (dsm.ordering[c.row], dsm.ordering[c.col])
            for c in back_edges[:SUMMARY_BACK_EDGE_SAMPLE]
        ),
        cross_group_edge_count=cross_group,
        unparsed_files=dsm.unparsed_files,
        unreadable_dirs=dsm.unreadable_dirs,
    )


def _dependency_rank(dsm: DSM) -> list[int]:
    """Each ordering position's place in the topological ordering of the same cells.

    Back-edges are read against that order whatever `group_by` laid the matrix
    out by. Community blocks are not a dependency order, so below the diagonal
    there names forward edges too, and every edge of an acyclic project could
    land there (#1213). Under `topological` the rank is the position itself.
    """
    if dsm.group_by == "topological":
        return list(range(len(dsm.ordering)))
    graph: nx.DiGraph = nx.DiGraph()
    graph.add_nodes_from(dsm.ordering)
    graph.add_edges_from((dsm.ordering[c.row], dsm.ordering[c.col]) for c in dsm.cells)
    topo_pos = {
        name: i for i, name in enumerate(m for g in group_by_topological(graph) for m in g.members)
    }
    return [topo_pos[name] for name in dsm.ordering]


def build_dsm(
    graph: nx.DiGraph,
    *,
    group_by: GroupBy = "community",
    weight: Weight = "imports",
    focus: str | None = None,
    focus_depth: int = 1,
    package: str | None = None,
    suggest: Callable[[Iterable[str], str], list[str]] | None = None,
) -> DSM:
    """Build a DSM from an import graph.

    Operates on the internal subgraph (external nodes excluded; the
    audience is structural reasoning about your own code, not vendor
    surface). Applies `package`, then `focus`, in that order.

    Raises `ValueError` when `package` matches no internal module, or `focus`
    is not one (inside `package`, when both are given). An empty matrix reads
    as `back_edge_count=0`, which is also what a clean project reports, so a
    mistyped name must be refused rather than answered with a zero.

    `suggest` (the front ends pass `archy.graph.suggest_modules`; it is injected
    because `archy.yaml` puts this module in the `metrics` layer and forbids
    `metrics -> graph`, which `archy check .` enforces) names the near misses in
    that refusal (#643).
    """
    scope = DsmScope(package=package, focus=focus, focus_depth=focus_depth)
    sub = narrow_to_scope(graph, scope, suggest)
    groups = GROUPERS.get(group_by, group_by_topological)(sub)

    ordering: list[str] = []
    for g in groups:
        ordering.extend(g.members)
    pos = {name: i for i, name in enumerate(ordering)}
    cells = _cells_for(sub, pos, weight)

    return DSM(
        ordering=tuple(ordering),
        groups=tuple(groups),
        cells=tuple(cells),
        group_by=group_by,
        weight=weight,
        unparsed_files=scan_caveats(graph).unparsed_files,
        unreadable_dirs=scan_caveats(graph).unreadable_dirs,
    )


def _cell_weight(data: dict, weight: Weight) -> float:
    if weight == "imports":
        return 1.0
    cc = data.get("call_count", 0)
    return float(cc) if cc > 0 else 1.0


def _cells_for(sub: nx.DiGraph, pos: dict[str, int], weight: Weight) -> list[DSMCell]:
    cells: list[DSMCell] = []
    for u, v, data in sub.edges(data=True):
        if u not in pos or v not in pos:
            continue
        cells.append(DSMCell(row=pos[u], col=pos[v], weight=_cell_weight(data, weight)))
    cells.sort(key=lambda c: (c.row, c.col))
    return cells
