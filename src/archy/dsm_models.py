"""The data types of a Design Structure Matrix (`archy.dsm`).

archy:owns        DSM, DSMCell, DSMDiff, DSMEdgeName, DSMGroup, DSMGroupSummary,
                  DSMSummary
archy:mirrored-by DSMCell -> archy.dsm, archy.dsm_diff, archy.dsm_io, archy.dsm_render,
                  archy.render, DSMDiff -> archy.dsm, archy.dsm_diff, archy.dsm_render,
                  archy.mcp_runs_graph, DSMEdgeName -> archy.dsm, archy.dsm_diff,
                  DSMGroup -> archy.dsm, archy.dsm_grouping, archy.dsm_io,
                  DSMSummary -> archy.dsm, archy.mcp_runs_graph
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

GroupBy = Literal["community", "layer", "topological"]
Weight = Literal["imports", "calls"]


class DSMCell(BaseModel):
    """A non-empty entry in the matrix. (row, col) index into `DSM.ordering`."""

    model_config = ConfigDict(frozen=True)

    row: int
    col: int
    weight: float


class DSMGroup(BaseModel):
    """A contiguous block of `ordering` sharing a group label."""

    model_config = ConfigDict(frozen=True)

    label: str
    members: tuple[str, ...]


class DSM(BaseModel):
    """Sparse DSM. `ordering` is the row/col order; `cells` lists non-empty entries.

    `groups[i].members` is a contiguous slice of `ordering`. Cell positions
    are int indices into `ordering`, so an agent can reconstruct the dense
    matrix by walking cells and indexing by `(row, col)`.
    """

    model_config = ConfigDict(frozen=True)

    ordering: tuple[str, ...]
    groups: tuple[DSMGroup, ...]
    cells: tuple[DSMCell, ...]
    group_by: GroupBy
    weight: Weight
    # Files that did not parse cleanly, so their edges may be missing (#1329).
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()


class DSMEdgeName(BaseModel):
    """An edge a `DSMDiff` reports, named, so it needs no ordering to read (#1214).

    `previous_weight` is set only for a weight change: the weight in `before`.
    """

    model_config = ConfigDict(frozen=True)

    source: str
    target: str
    weight: float
    previous_weight: float | None = None


class DSMDiff(BaseModel):
    """Structured diff between two DSMs over the union of their nodes.

    Edges are matched by (source_name, target_name), so node additions and
    removals are tracked explicitly in `nodes_added` / `nodes_removed`. Cell
    indices are ordering-relative: `added` / `new_back_edges` index `after`,
    while `removed` index `before`; never index one's cells into the other.

    `new_back_edges` lists the added edges that close a cycle, whatever the
    ordering: the two modules share a strongly connected component of `after`
    and would not without the edges the edit added. An addition inside a
    component that stands without the additions is left out, as is a self-loop.
    An edge one snapshot's filter left out looks added or removed, as in `added`.

    The cells carry indices and no names, so each list has a named twin in the
    same order: `added_edges`, `removed_edges`, `weight_changed_edges` and
    `cycle_closing_edges` (the twin of `new_back_edges`). Read those; the cells
    stay for callers that already index them (#1214).
    """

    model_config = ConfigDict(frozen=True)

    added: tuple[DSMCell, ...]
    removed: tuple[DSMCell, ...]
    weight_changed: tuple[tuple[DSMCell, DSMCell], ...]
    nodes_added: tuple[str, ...]
    nodes_removed: tuple[str, ...]
    new_back_edges: tuple[DSMCell, ...]
    added_edges: tuple[DSMEdgeName, ...] = ()
    removed_edges: tuple[DSMEdgeName, ...] = ()
    weight_changed_edges: tuple[DSMEdgeName, ...] = ()
    cycle_closing_edges: tuple[DSMEdgeName, ...] = ()
    # The same for the saved DSM: it may be missing edges from these.
    base_unparsed_files: tuple[str, ...] = ()
    # Files that did not parse cleanly, so their edges may be missing (#1329).
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()


SHOWN_GROUPS = 50


class DSMGroupSummary(BaseModel):
    """A group's label and size, without its member name list.

    The full `DSMGroup.members` tuples are the bulk of a large DSM's payload
    (every module name, repeated in `ordering`); the summary keeps only the
    block structure (how many blocks, how big) that orients an agent.
    """

    model_config = ConfigDict(frozen=True)

    label: str
    size: int


class DSMSummary(BaseModel):
    """Compact, count-oriented view of a DSM for concise-by-default output.

    Derived from an already-built `DSM` by `summarize_dsm`; carries the
    block structure and the cycle-localizing back-edges without the full
    `cells`/`ordering`/`members`, so its size is bounded by the number of
    groups (plus a capped back-edge sample) rather than the module count.
    An agent that needs the full matrix re-requests with
    `response_format="full"`.

    `back_edges` are the load-bearing signal: cells whose source sits later
    than the target in the SCC-condensed topological ordering, i.e. an edge
    that points against dependency order. Under `group_by="topological"` that
    is `row > col`; under `community` and `layer` the same edges are counted,
    though they need not sit below the diagonal there (#1213), so an acyclic
    project reports 0 whatever the grouping. Unlike `DSMDiff.new_back_edges`,
    this is a layout measure, not a comparison of strongly connected components.
    SCC members are ordered to minimise the edges that point backwards within
    the component: exact for small SCCs, greedy for very large ones, so an
    isomorphic cycle no longer changes its count when its modules are renamed
    (#1598). `cross_group_edge_count` is the inter-block coupling
    (edges whose endpoints fall in different groups).
    """

    model_config = ConfigDict(frozen=True)

    group_by: GroupBy
    weight: Weight
    module_count: int
    cell_count: int
    group_count: int
    groups: tuple[DSMGroupSummary, ...]
    # Left out of `groups` over MCP (#1970): communities of one module, which
    # a count says all of, and groups past the largest `SHOWN_GROUPS`.
    singleton_groups: int = 0
    groups_omitted: int = 0
    back_edge_count: int
    back_edges: tuple[tuple[str, str], ...]
    cross_group_edge_count: int
    # Files that did not parse cleanly, so their edges may be missing (#1329).
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()

    def shortened(self) -> DSMSummary:
        """The MCP answer. A layer of one keeps its row: it has a name."""
        folded = self.group_by == "community"
        named = tuple(g for g in self.groups if not folded or g.size > 1)
        largest = sorted(range(len(named)), key=lambda n: -named[n].size)[:SHOWN_GROUPS]
        return self.model_copy(
            update={
                "groups": tuple(named[n] for n in sorted(largest)),
                "singleton_groups": len(self.groups) - len(named),
                "groups_omitted": len(named) - len(largest),
            }
        )
