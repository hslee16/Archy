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

archy:owns        DSM, DSMCell, DSMDiff, DSMEdgeName, DSMGroup, DSMGroupSummary,
                  DSMSummary, build_dsm, diff_dsm, dsm_from_dict, read_dsm,
                  render_ascii, render_diff_text, render_json, summarize_dsm, write_dsm
archy:mirrored-by DSM -> archy.mcp_runs_graph, archy.mcp_tools_graph, archy.render,
                  DSMDiff -> archy.mcp_runs_graph, archy.mcp_tools_graph,
                  DSMSummary -> archy.mcp_runs_graph, archy.mcp_tools_graph,
                  build_dsm -> archy.cli_graph, archy.mcp_runs_graph, archy.simulate,
                  bench.simulate_oracle, diff_dsm -> archy.cli_graph,
                  archy.mcp_runs_graph, archy.simulate, bench.simulate_oracle,
                  read_dsm -> archy.cli_graph, archy.mcp_runs_graph,
                  summarize_dsm -> archy.mcp_runs_graph, archy.render
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal, cast

import networkx as nx
from pydantic import BaseModel, ConfigDict, ValidationError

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
    back_edge_count: int
    back_edges: tuple[tuple[str, str], ...]
    cross_group_edge_count: int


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
        name: i for i, name in enumerate(m for g in _group_by_topological(graph) for m in g.members)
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
    sub = _narrow_to_scope(_internal_subgraph(graph), package, focus, focus_depth, suggest)
    groups = _GROUPERS.get(group_by, _group_by_topological)(sub)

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
    )


def _did_you_mean(
    suggest: Callable[[Iterable[str], str], list[str]] | None, known: Iterable[str], ref: str
) -> str:
    near = suggest(known, ref) if suggest is not None else []
    return f"; did you mean {', '.join(near)}?" if near else ""


def _narrow_to_scope(
    sub: nx.DiGraph,
    package: str | None,
    focus: str | None,
    focus_depth: int,
    suggest: Callable[[Iterable[str], str], list[str]] | None,
) -> nx.DiGraph:
    """Apply `package` then `focus`, refusing a name that matches nothing."""
    if package is not None:
        sub = _narrow_to_package(sub, package, suggest)
    if focus is not None:
        within = f" within package {package!r}" if package is not None else ""
        sub = _narrow_to_focus(sub, (focus, focus_depth), within, suggest)
    return sub


def _narrow_to_package(
    sub: nx.DiGraph,
    package: str,
    suggest: Callable[[Iterable[str], str], list[str]] | None,
) -> nx.DiGraph:
    narrowed = _filter_by_package(sub, package)
    if not narrowed:
        # The filter matches on dot boundaries, so a trailing dot is not a near miss.
        hint = _did_you_mean(suggest, sub, package.rstrip("."))
        raise ValueError(f"package {package!r} matches no internal module{hint}")
    return narrowed


def _narrow_to_focus(
    sub: nx.DiGraph,
    focus_spec: tuple[str, int],
    within: str,
    suggest: Callable[[Iterable[str], str], list[str]] | None,
) -> nx.DiGraph:
    focus, depth = focus_spec
    if focus not in sub:
        hint = _did_you_mean(suggest, sub, focus)
        raise ValueError(f"focus {focus!r} is not an internal module{within}{hint}")
    return _filter_by_focus(sub, focus, depth)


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


def _ordered_subgraph(graph: nx.DiGraph, keep: set[str]) -> nx.DiGraph:
    # Graph.subgraph may iterate a small filter set in hash order. A predicate
    # keeps the parent graph's order, which breaks ties in topological_sort.
    return nx.subgraph_view(graph, filter_node=keep.__contains__).copy()


def _internal_subgraph(graph: nx.DiGraph) -> nx.DiGraph:
    internal = {n for n, d in graph.nodes(data=True) if not d.get("external")}
    return _ordered_subgraph(graph, internal)


def _filter_by_package(graph: nx.DiGraph, prefix: str) -> nx.DiGraph:
    keep = {n for n in graph.nodes() if n == prefix or n.startswith(prefix + ".")}
    return _ordered_subgraph(graph, keep)


def _filter_by_focus(graph: nx.DiGraph, focus: str, depth: int) -> nx.DiGraph:
    keep: set[str] = {focus}
    frontier: set[str] = {focus}
    for _ in range(max(depth, 0)):
        next_frontier: set[str] = set()
        for n in frontier:
            next_frontier.update(graph.successors(n))
            next_frontier.update(graph.predecessors(n))
        next_frontier -= keep
        keep.update(next_frontier)
        frontier = next_frontier
        if not frontier:
            break
    return _ordered_subgraph(graph, keep)


def _scc_condensation(graph: nx.DiGraph) -> tuple[list[set[str]], nx.DiGraph]:
    sccs = [set(comp) for comp in nx.strongly_connected_components(graph)]
    cond = nx.condensation(graph, scc=sccs)
    return sccs, cond


_FAS_EXACT_LIMIT = 16


def _back_edge_order(graph: nx.DiGraph, members: Iterable[str]) -> tuple[str, ...]:
    """Order one SCC to minimise edges pointing backwards inside it.

    Alphabetical order made `back_edge_count` depend on module names: the same
    3-cycle reports one back edge under one spelling and two under a rotation
    (#1598). Minimum feedback arc set is NP-hard, so small SCCs are solved
    exactly and larger ones use a deterministic source/sink peel.
    """
    nodes = tuple(sorted(members))
    if len(nodes) < 2:
        return nodes
    if len(nodes) <= _FAS_EXACT_LIMIT:
        return _minimum_back_edge_order(graph, nodes)
    return _greedy_back_edge_order(graph, nodes)


def _minimum_back_edge_order(graph: nx.DiGraph, nodes: tuple[str, ...]) -> tuple[str, ...]:
    """Exact minimum feedback arc order via subset DP, for a small SCC.

    `dp[mask]` is the fewest backward edges in any ordering of `mask`. Adding
    `v` after `mask` costs one edge per `v -> earlier` edge. The first vertex
    is then chosen from the completed table, so a tie resolves to the
    lexicographically smallest optimal order.
    """
    outgoing, incoming = _scc_bit_edges(graph, nodes)
    dp = _minimum_costs(outgoing)
    mask = (1 << len(nodes)) - 1
    order: list[str] = []
    while mask:
        vertex = _first_optimal_vertex(dp, incoming, mask)
        order.append(nodes[vertex])
        mask ^= 1 << vertex
    return tuple(order)


def _scc_bit_edges(graph: nx.DiGraph, nodes: tuple[str, ...]) -> tuple[list[int], list[int]]:
    """Each node's outgoing and incoming neighbours inside the SCC, as bit masks."""
    index = {name: i for i, name in enumerate(nodes)}
    outgoing = [0] * len(nodes)
    incoming = [0] * len(nodes)
    for source in nodes:
        source_i = index[source]
        for target in graph.successors(source):
            target_i = index.get(target)
            if target_i is None:
                continue
            outgoing[source_i] |= 1 << target_i
            incoming[target_i] |= 1 << source_i
    return outgoing, incoming


def _minimum_costs(outgoing: list[int]) -> list[int]:
    """`dp[mask]`: the fewest backward edges in any ordering of `mask`."""
    full = (1 << len(outgoing)) - 1
    unreachable = len(outgoing) * len(outgoing) + 1
    dp = [unreachable] * (full + 1)
    dp[0] = 0
    for mask in range(full + 1):
        base = dp[mask]
        if base == unreachable:
            continue
        _relax_supersets(mask, full, base, outgoing, dp)
    return dp


def _relax_supersets(mask: int, full: int, base: int, outgoing: list[int], dp: list[int]) -> None:
    """Relax every ordering that appends one more vertex to `mask`."""
    remaining = full ^ mask
    while remaining:
        bit = remaining & -remaining
        vertex = bit.bit_length() - 1
        nxt = mask | bit
        cost = base + (outgoing[vertex] & mask).bit_count()
        if cost < dp[nxt]:
            dp[nxt] = cost
        remaining ^= bit


def _first_optimal_vertex(dp: list[int], incoming: list[int], mask: int) -> int:
    """The smallest-index vertex that can start an optimal ordering of `mask`."""
    remaining = mask
    while remaining:
        bit = remaining & -remaining
        vertex = bit.bit_length() - 1
        rest = mask ^ bit
        # `vertex` first contributes only the edges later vertices send to it.
        if dp[rest] + (incoming[vertex] & rest).bit_count() == dp[mask]:
            return vertex
        remaining ^= bit
    raise AssertionError("every reachable mask has an optimal first vertex")


def _degrees_within(
    graph: nx.DiGraph, remaining: set[str]
) -> tuple[dict[str, int], dict[str, int]]:
    """In/out degrees counting only edges whose other endpoint is still remaining."""
    outgoing = dict.fromkeys(remaining, 0)
    incoming = dict.fromkeys(remaining, 0)
    for source in remaining:
        for target in graph.successors(source):
            if target in remaining:
                outgoing[source] += 1
                incoming[target] += 1
    return outgoing, incoming


def _peel_choice(
    remaining: set[str], outgoing: dict[str, int], incoming: dict[str, int]
) -> tuple[str, bool]:
    """The next vertex to peel, and whether it belongs at the front."""
    for degree, to_left in ((outgoing, False), (incoming, True)):
        zeroes = [name for name in remaining if degree[name] == 0]
        if zeroes:
            return min(zeroes), to_left
    # No source or sink: peel the vertex that leaves the most edges pointing
    # forward, breaking a tie by degree and then by name for stable output.
    vertex = min(
        remaining,
        key=lambda name: (
            -(outgoing[name] - incoming[name]),
            -outgoing[name],
            incoming[name],
            name,
        ),
    )
    return vertex, True


def _drop_degrees(
    graph: nx.DiGraph,
    remaining: set[str],
    vertex: str,
    outgoing: dict[str, int],
    incoming: dict[str, int],
) -> None:
    """Remove `vertex` and decrement the degrees of its still-remaining neighbours."""
    remaining.remove(vertex)
    for pred in remaining.intersection(graph.predecessors(vertex)):
        outgoing[pred] -= 1
    for succ in remaining.intersection(graph.successors(vertex)):
        incoming[succ] -= 1


def _greedy_back_edge_order(graph: nx.DiGraph, nodes: tuple[str, ...]) -> tuple[str, ...]:
    """Source/sink peel for an SCC too large for the exact subset DP."""
    remaining = set(nodes)
    outgoing, incoming = _degrees_within(graph, remaining)
    left: list[str] = []
    right: deque[str] = deque()
    while remaining:
        vertex, to_left = _peel_choice(remaining, outgoing, incoming)
        if to_left:
            left.append(vertex)
        else:
            right.appendleft(vertex)
        _drop_degrees(graph, remaining, vertex, outgoing, incoming)
    return tuple(left + list(right))


def _group_by_topological(graph: nx.DiGraph) -> list[DSMGroup]:
    """SCC-condensed topological ordering. One group per SCC (size > 1 only)."""
    if graph.number_of_nodes() == 0:
        return []
    sccs, cond = _scc_condensation(graph)
    topo = list(nx.topological_sort(cond))
    groups: list[DSMGroup] = []
    singleton_buffer: list[str] = []
    scc_count = 0  # SCC label index; len(groups) would skip numbers and shift
    # whenever an interleaved DAG group was appended just before an SCC.
    for scc_idx in topo:
        members = _back_edge_order(graph, sccs[scc_idx])
        if len(members) == 1:
            singleton_buffer.extend(members)
            continue
        if singleton_buffer:
            groups.append(DSMGroup(label="DAG", members=tuple(singleton_buffer)))
            singleton_buffer = []
        groups.append(DSMGroup(label=f"SCC-{scc_count}", members=tuple(members)))
        scc_count += 1
    if singleton_buffer:
        groups.append(DSMGroup(label="DAG", members=tuple(singleton_buffer)))
    return groups


def _group_by_community(graph: nx.DiGraph) -> list[DSMGroup]:
    if graph.number_of_edges() == 0 or graph.number_of_nodes() < 2:
        return (
            [DSMGroup(label="Community-0", members=tuple(sorted(graph.nodes())))]
            if graph.number_of_nodes()
            else []
        )
    communities = list(nx.community.greedy_modularity_communities(graph))
    # Sort communities by size (largest first) for a stable visual layout.
    communities.sort(key=lambda c: -len(c))
    return [
        DSMGroup(label=f"Community-{i}", members=tuple(sorted(comm)))
        for i, comm in enumerate(communities)
    ]


def _group_by_layer(graph: nx.DiGraph) -> list[DSMGroup]:
    """Bucket nodes by longest-path depth in the SCC condensation."""
    if graph.number_of_nodes() == 0:
        return []
    sccs, cond = _scc_condensation(graph)
    scc_of = {n: i for i, comp in enumerate(sccs) for n in comp}
    depth = _longest_path_depths(cond)
    by_layer: dict[int, list[str]] = {}
    for node in graph.nodes():
        by_layer.setdefault(depth[scc_of[node]], []).append(node)
    return [
        DSMGroup(label=f"Layer-{d}", members=tuple(sorted(by_layer[d]))) for d in sorted(by_layer)
    ]


_GROUPERS = {
    "community": _group_by_community,
    "layer": _group_by_layer,
    "topological": _group_by_topological,
}


def _longest_path_depths(cond: nx.DiGraph) -> dict[int, int]:
    depth: dict[int, int] = dict.fromkeys(cond.nodes(), 0)
    for scc_idx in nx.topological_sort(cond):
        for pred in cond.predecessors(scc_idx):
            if depth[pred] + 1 > depth[scc_idx]:
                depth[scc_idx] = depth[pred] + 1
    return depth


def _cell_glyph(weight: float, mode: Weight) -> str:
    if mode == "imports":
        return "X"
    w = round(weight)
    if w <= 0:
        return "."
    if w < 10:
        return str(w)
    return "+"


def render_ascii(
    dsm: DSM,
    *,
    label_width: int = 24,
    max_nodes: int = 80,
) -> str:
    """Render a DSM as ASCII. Rejects matrices wider than `max_nodes`.

    For larger graphs the caller should re-build with `focus` or
    `package` filters, or switch to JSON. The reject is deliberate:
    ASCII at 200+ columns is unreadable even with horizontal scroll.
    """
    n = len(dsm.ordering)
    if n == 0:
        return "DSM: empty graph (no internal modules after filtering).\n"
    if n > max_nodes:
        return (
            f"DSM: {n} modules exceeds max_nodes={max_nodes} for ASCII rendering. "
            "Re-run with --focus=<module>, --package=<prefix>, or --format=json.\n"
        )

    cell_lookup: dict[tuple[int, int], float] = {(c.row, c.col): c.weight for c in dsm.cells}
    boundaries = _group_boundaries(dsm)

    idx_pad = len(str(n))
    out: list[str] = [f"DSM (n={n}, group={dsm.group_by}, weight={dsm.weight})\n"]
    out.extend(_legend_lines(dsm, idx_pad))
    out.extend(_group_lines(dsm))

    cell_w = max(2, idx_pad + 1)
    label_prefix = " " * (idx_pad + 2 + label_width + 1)

    header_glyphs = [str(i + 1) for i in range(n)]
    out.append(label_prefix + _join_row(header_glyphs, boundaries, cell_w))

    sep_glyphs: list[str] = ["-" * (cell_w - 1) for _ in range(n)]
    out.append(
        label_prefix + _join_row(sep_glyphs, boundaries, cell_w).replace(" ", "-").replace("|", "+")
    )

    for r in range(n):
        if r in boundaries and r != 0:
            out.append("")
        row_glyphs = _row_glyphs(r, n, cell_lookup, dsm.weight)
        label = _short_label(dsm.ordering[r], label_width)
        prefix = f"{str(r + 1).rjust(idx_pad)} {label.ljust(label_width)} "
        out.append(prefix + _join_row(row_glyphs, boundaries, cell_w))

    return "\n".join(out) + "\n"


def _legend_lines(dsm: DSM, idx_pad: int) -> list[str]:
    lines = ["Legend:"]
    for i, name in enumerate(dsm.ordering, start=1):
        lines.append(f"  {str(i).rjust(idx_pad)}: {name}")
    lines.append("")
    return lines


def _join_row(cells: list[str], boundaries: set[int], cell_w: int) -> str:
    rendered: list[str] = []
    for i, glyph in enumerate(cells):
        if i in boundaries and i != 0:
            rendered.append("|")
        rendered.append(glyph.rjust(cell_w - 1))
    return " ".join(rendered)


def _short_label(label: str, width: int) -> str:
    if len(label) > width:
        return "..." + label[-(width - 3) :]
    return label


def _group_lines(dsm: DSM) -> list[str]:
    """The `Groups:` legend with 1-based index ranges, or nothing when there are no groups
    or `group_by` is `topological`."""
    if not dsm.groups or dsm.group_by == "topological":
        return []
    lines = ["Groups:"]
    offset = 0
    for g in dsm.groups:
        lo = offset + 1
        hi = offset + len(g.members)
        lines.append(f"  [{lo}-{hi}] {g.label}")
        offset = hi
    lines.append("")
    return lines


def _row_glyphs(
    r: int, n: int, cell_lookup: dict[tuple[int, int], float], weight: Weight
) -> list[str]:
    row_glyphs: list[str] = []
    for c in range(n):
        if r == c:
            row_glyphs.append("\\")
        elif (r, c) in cell_lookup:
            row_glyphs.append(_cell_glyph(cell_lookup[(r, c)], weight))
        else:
            row_glyphs.append(".")
    return row_glyphs


def _group_boundaries(dsm: DSM) -> set[int]:
    """Indices at which a new group starts (excluding 0)."""
    boundaries: set[int] = set()
    offset = 0
    for g in dsm.groups:
        if offset != 0:
            boundaries.add(offset)
        offset += len(g.members)
    return boundaries


def render_json(dsm: DSM) -> dict[str, object]:
    """JSON-serializable dict. Stable key order for diff-friendly output."""
    return {
        "n": len(dsm.ordering),
        "group_by": dsm.group_by,
        "weight": dsm.weight,
        "ordering": list(dsm.ordering),
        "groups": [{"label": g.label, "members": list(g.members)} for g in dsm.groups],
        "cells": [{"row": c.row, "col": c.col, "weight": c.weight} for c in dsm.cells],
    }


def dsm_from_dict(payload: dict[str, object]) -> DSM:
    ordering = cast(list[str], payload["ordering"])
    raw_groups = cast(list[dict[str, object]], payload["groups"])
    raw_cells = cast(list[dict[str, object]], payload["cells"])
    return DSM(
        ordering=tuple(ordering),
        groups=tuple(
            DSMGroup(
                label=cast(str, g["label"]),
                members=tuple(cast(list[str], g["members"])),
            )
            for g in raw_groups
        ),
        cells=tuple(
            DSMCell(
                row=cast(int, c["row"]),
                col=cast(int, c["col"]),
                weight=cast(float, c["weight"]),
            )
            for c in raw_cells
        ),
        group_by=cast(GroupBy, payload["group_by"]),
        weight=cast(Weight, payload["weight"]),
    )


def write_dsm(dsm: DSM, path: Path) -> None:
    import json

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(render_json(dsm), indent=2, sort_keys=True))


def read_dsm(path: Path) -> DSM | None:
    """Load a DSM snapshot, or None when `path` does not exist.

    A file that is not a DSM snapshot raises ValueError. The message names
    the path and the reason, and tells the caller to write one with
    `archy dsm --format json`.
    """
    import json

    if not path.exists():
        return None
    if path.is_dir():
        raise ValueError(
            f"{path} is a directory, not a DSM snapshot (write one with `archy dsm --format json`)"
        )
    try:
        return dsm_from_dict(json.loads(path.read_text()))
    except (json.JSONDecodeError, KeyError, TypeError, ValidationError) as exc:
        if isinstance(exc, KeyError):
            missing = exc.args[0] if exc.args else exc
            reason = f"missing {missing!r}"
        else:
            reason = str(exc)
        raise ValueError(
            f"{path} is not a DSM snapshot (write one with `archy dsm --format json`): {reason}"
        ) from exc


def diff_dsm(before: DSM, after: DSM) -> DSMDiff:
    """Diff two DSMs by (source_name, target_name).

    Operates on names rather than positions so the diff is meaningful
    when reordering changes (e.g. after community detection re-runs on
    a slightly different graph). `new_back_edges` compares strongly
    connected components, so it does not depend on either ordering; only its
    cells index `after.ordering`.
    """
    before_edges = _name_indexed(before)
    after_edges = _name_indexed(after)
    added, weight_changed, new_back_edges = _changes_in_after(
        before_edges,
        after_edges,
        _scc_index(after.ordering, before_edges.keys() & after_edges.keys()),
        _scc_index(after.ordering, after_edges),
    )
    removed = [cell for key, cell in before_edges.items() if key not in after_edges]

    before_nodes = set(before.ordering)
    after_nodes = set(after.ordering)
    nodes_added = tuple(sorted(after_nodes - before_nodes))
    nodes_removed = tuple(sorted(before_nodes - after_nodes))

    added.sort(key=lambda c: (c.row, c.col))
    removed.sort(key=lambda c: (c.row, c.col))
    new_back_edges.sort(key=lambda c: (c.row, c.col))

    return DSMDiff(
        added=tuple(added),
        removed=tuple(removed),
        weight_changed=tuple(weight_changed),
        nodes_added=nodes_added,
        nodes_removed=nodes_removed,
        new_back_edges=tuple(new_back_edges),
        added_edges=_named(added, after),
        removed_edges=_named(removed, before),
        weight_changed_edges=_named_changes(weight_changed, after),
        cycle_closing_edges=_named(new_back_edges, after),
    )


def _named(cells: list[DSMCell], dsm: DSM) -> tuple[DSMEdgeName, ...]:
    """`cells` as named edges, resolved against the ordering they index."""
    return tuple(
        DSMEdgeName(source=dsm.ordering[c.row], target=dsm.ordering[c.col], weight=c.weight)
        for c in cells
    )


def _named_changes(pairs: list[tuple[DSMCell, DSMCell]], after: DSM) -> tuple[DSMEdgeName, ...]:
    """Each (before cell, after cell) pair as one named edge carrying both weights."""
    return tuple(
        DSMEdgeName(
            source=after.ordering[new.row],
            target=after.ordering[new.col],
            weight=new.weight,
            previous_weight=old.weight,
        )
        for old, new in pairs
    )


def _changes_in_after(
    before_edges: dict[tuple[str, str], DSMCell],
    after_edges: dict[tuple[str, str], DSMCell],
    kept_scc: dict[str, int],
    after_scc: dict[str, int],
) -> tuple[list[DSMCell], list[tuple[DSMCell, DSMCell]], list[DSMCell]]:
    """Edges new in `after`, edges whose weight changed, and the new ones that close a cycle."""
    added: list[DSMCell] = []
    weight_changed: list[tuple[DSMCell, DSMCell]] = []
    new_back_edges: list[DSMCell] = []
    for key, after_cell in after_edges.items():
        before_cell = before_edges.get(key)
        if before_cell is None:
            added.append(after_cell)
            if _closes_cycle(key, kept_scc, after_scc):
                new_back_edges.append(after_cell)
        elif before_cell.weight != after_cell.weight:
            weight_changed.append((before_cell, after_cell))
    return added, weight_changed, new_back_edges


def _closes_cycle(
    key: tuple[str, str], kept_scc: dict[str, int], after_scc: dict[str, int]
) -> bool:
    """True when the edge joins two modules into one component only the additions made."""
    source, target = key
    if source == target:
        return False
    joined_after = after_scc[source] == after_scc[target]
    return joined_after and kept_scc[source] != kept_scc[target]


def _scc_index(nodes: Iterable[str], edges: Iterable[tuple[str, str]]) -> dict[str, int]:
    graph: nx.DiGraph = nx.DiGraph()
    graph.add_nodes_from(nodes)
    graph.add_edges_from(edges)
    return {
        node: i
        for i, component in enumerate(nx.strongly_connected_components(graph))
        for node in component
    }


def _name_indexed(dsm: DSM) -> dict[tuple[str, str], DSMCell]:
    return {(dsm.ordering[c.row], dsm.ordering[c.col]): c for c in dsm.cells}


def _edge_section(
    title: str, cells: tuple[DSMCell, ...], dsm: DSM, *, cap: int | None
) -> list[str]:
    """A blank line, `title (N):`, and up to `cap` edges named against `dsm`."""
    shown = cells if cap is None else cells[:cap]
    lines = ["", f"{title} ({len(cells)}):"]
    lines.extend(f"  {dsm.ordering[c.row]} -> {dsm.ordering[c.col]}" for c in shown)
    if cap is not None and len(cells) > cap:
        lines.append(f"  ... and {len(cells) - cap} more")
    return lines


def render_diff_text(diff: DSMDiff, after: DSM, before: DSM) -> str:
    """Render a DSMDiff as a short agent-friendly text summary.

    Both DSMs are required because cell indices are ordering-relative: `added`
    / `new_back_edges` cells index `after.ordering`, while `removed` cells index
    `before.ordering`. Resolving each against its own DSM is what lets removed
    edges print real names (e.g. `a -> b`) symmetrically with added edges,
    rather than bare, easily-misread positional indices.
    """
    lines: list[str] = []
    lines.append(
        f"DSM diff: +{len(diff.added)} cells, -{len(diff.removed)} cells, "
        f"~{len(diff.weight_changed)} weight changes, "
        f"+{len(diff.nodes_added)} modules, -{len(diff.nodes_removed)} modules."
    )

    if diff.new_back_edges:
        lines.extend(_edge_section("Cycle-closing edges", diff.new_back_edges, after, cap=None))
    if diff.added and not diff.new_back_edges:
        lines.extend(_edge_section("Added edges", diff.added, after, cap=10))
    if diff.removed:
        # removed cells index `before.ordering`, never `after`.
        lines.extend(_edge_section("Removed edges", diff.removed, before, cap=10))
    return "\n".join(lines) + "\n"
