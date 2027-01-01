"""Strongly-connected-component cycle detection over an import graph.

archy:owns        Cycle, CycleEdge, CycleScan, find_cycles, scan_cycles, shortened
archy:mirrored-by CycleEdge -> archy.cli_render_history, archy.diff,
                  CycleScan -> archy.cli_render_history, archy.mcp_runs_check,
                  scan_cycles -> archy.cli_history, archy.mcp_runs_check,
                  shortened -> archy.diff_models, archy.mcp_runs_check,
                  archy.mcp_runs_diff
"""

from __future__ import annotations

import networkx as nx
from pydantic import BaseModel, ConfigDict, Field, computed_field

from archy.graph_assemble import internal_module_count
from archy.scan_caveats import NamespaceGap, scan_caveats


class CycleEdge(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: str
    target: str
    lines: tuple[int, ...]
    # Repo-relative path of `source`'s file, where `lines` are (#522). "" when the
    # graph cannot say; the default keeps an old snapshot loading.
    path: str = ""
    # True when every import behind this edge is inside a function or a PEP 810
    # `lazy import`, so it does not run while the module is imported (#1191).
    deferred: bool = False
    # `("import",)`, `("call",)` or both, and the call-site lines: a call-only edge
    # has no import `lines`, so without these it printed `(line: ?)` (#1205).
    kinds: tuple[str, ...] = ()
    call_lines: tuple[int, ...] = ()
    # The names the link takes from `target`, None when unknown (#1720).
    names: tuple[str, ...] | None = None


class Cycle(BaseModel):
    model_config = ConfigDict(frozen=True)

    modules: tuple[str, ...]
    edges: tuple[CycleEdge, ...]
    # How many of `edges` exist only through `if TYPE_CHECKING:` imports. A cycle
    # whose count is not zero may be breakable by leaving those edges out, which
    # is what `exclude_type_checking` does (#520).
    type_checking_edges: int = 0
    # How many of `edges` are deferred, and whether the cycle can fail at import
    # time: False only when dropping the deferred and TYPE_CHECKING-only edges
    # leaves no cycle (#1191, #1919).
    # A label and an ordering; the cycle still counts.
    deferred_edges: int = 0
    import_time: bool = True
    # False for a cycle read from a baseline that did not record `import_time`.
    import_time_known: bool = Field(default=True, exclude=True)
    # `(modules, edges)` before `shortened` cut the row; None on a whole one.
    uncut: tuple[int, int] | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def size(self) -> int:
        """Modules in the cycle, listed or not."""
        return self.uncut[0] if self.uncut else len(self.modules)

    @computed_field
    @property
    def edge_count(self) -> int:
        """Edges inside the cycle, listed or not."""
        return self.uncut[1] if self.uncut else len(self.edges)

    @computed_field
    @property
    def modules_omitted(self) -> int:
        return self.size - len(self.modules)

    @computed_field
    @property
    def edges_omitted(self) -> int:
        return self.edge_count - len(self.edges)


# What a row keeps by default where an agent reads it: a 157-module cycle is
# 143 kB of edges, past a client's output limit (#1969).
SHOWN_MODULES = 25
SHOWN_EDGES = 20


def shortened(cycle: Cycle) -> Cycle:
    """`cycle` cut to its first modules and edges, saying how many it left out."""
    if len(cycle.modules) <= SHOWN_MODULES and len(cycle.edges) <= SHOWN_EDGES:
        return cycle
    return cycle.model_copy(
        update={
            "uncut": (cycle.size, cycle.edge_count),
            "modules": cycle.modules[:SHOWN_MODULES],
            "edges": cycle.edges[:SHOWN_EDGES],
        }
    )


class CycleScan(BaseModel):
    """`find_cycles` plus what excluding TYPE_CHECKING-only edges removed.

    `excluded_type_checking_edges` counts the TYPE_CHECKING-only edges that sat
    inside a cycle of the full graph. It is 0 when nothing was excluded, and it
    is the only trace of an exclusion that removed every cycle, so a clean
    result that is clean because of the flag says so.
    """

    model_config = ConfigDict(frozen=True)

    cycles: tuple[Cycle, ...]
    excluded_type_checking_edges: int = 0
    # Internal modules looked at (#1959), so a clean result says the scan saw something.
    modules_scanned: int = 0
    # Namespace directories the scan's imports point at but `roots:` did not name
    # (#586). A clean result next to a non-empty tuple is a graph that was never
    # joined, so it is carried on the scan rather than printed by one caller.
    namespace_gaps: tuple[NamespaceGap, ...] = ()
    # Directories the scan could not list (#1032); a clean result does not cover them.
    unreadable_dirs: tuple[str, ...] = ()
    # Files that did not parse cleanly (#1187): edges from them may be missing.
    unparsed_files: tuple[str, ...] = ()

    @property
    def has_scan_notes(self) -> bool:
        """Something about the scan itself must travel with the cycle list."""
        return bool(self.namespace_gaps or self.unreadable_dirs or self.unparsed_files)


def scan_cycles(
    graph: nx.DiGraph, *, min_size: int = 2, exclude_type_checking: bool = False
) -> CycleScan:
    """`find_cycles`, optionally leaving out edges that exist only under TYPE_CHECKING.

    With the flag off this is `find_cycles` plus a zero. With it on, cycles are
    found on a copy of the graph without the TYPE_CHECKING-only edges, and the
    count of the ones that sat inside a cycle of the full graph is reported.
    An edge any runtime import or call also supports is never excluded.
    """
    full = find_cycles(graph, min_size=min_size)
    gaps = scan_caveats(graph).namespace_gaps
    unreadable = scan_caveats(graph).unreadable_dirs
    unparsed = scan_caveats(graph).unparsed_files
    scanned = internal_module_count(graph)
    if not exclude_type_checking:
        return CycleScan(
            cycles=tuple(full),
            modules_scanned=scanned,
            namespace_gaps=gaps,
            unreadable_dirs=unreadable,
            unparsed_files=unparsed,
        )
    kept = graph.copy()
    kept.remove_edges_from(
        [(u, v) for u, v, only in graph.edges(data="type_checking_only", default=False) if only]
    )
    return CycleScan(
        cycles=tuple(find_cycles(kept, min_size=min_size)),
        excluded_type_checking_edges=sum(c.type_checking_edges for c in full),
        modules_scanned=scanned,
        namespace_gaps=gaps,
        unreadable_dirs=unreadable,
        unparsed_files=unparsed,
    )


def _has_eager_cycle(graph: nx.DiGraph, modules: set[str], edges: list[CycleEdge]) -> bool:
    """Is there a cycle among `modules` made only of edges that run at import time?

    Neither a function-level import nor one under `if TYPE_CHECKING:` does.
    """
    eager = nx.DiGraph()
    eager.add_nodes_from(modules)
    eager.add_edges_from(
        (e.source, e.target)
        for e in edges
        if not (e.deferred or graph[e.source][e.target].get("type_checking_only"))
    )
    return not nx.is_directed_acyclic_graph(eager)


def find_cycles(graph: nx.DiGraph, *, min_size: int = 2) -> list[Cycle]:
    """Return cycles in the graph: import-time ones first, then largest-first, then by qualname.

    A cycle is either a strongly-connected component of size >= min_size or
    a singleton SCC whose only node has a self-edge. Self-loops are always
    real cycles (a module importing itself), so we report them regardless
    of min_size; the gate only suppresses incidental singletons (DAG nodes
    that happen to be their own SCC because they have no inbound mutual
    relationship).
    """
    cycles = [
        _cycle(graph, component)
        for component in nx.strongly_connected_components(graph)
        if _is_cycle(graph, component, min_size)
    ]
    cycles.sort(key=lambda c: (not c.import_time, -len(c.modules), c.modules[0]))
    return cycles


def _is_cycle(graph: nx.DiGraph, component: set[str], min_size: int) -> bool:
    """A self-edge for a lone module, `min_size` members for a larger component."""
    if len(component) == 1:
        node = next(iter(component))
        return graph.has_edge(node, node)
    return len(component) >= min_size


def _cycle(graph: nx.DiGraph, component: set[str]) -> Cycle:
    modules = tuple(sorted(component))
    component_set = set(component)
    edges = _edges_within(graph, modules)
    guarded = sum(1 for e in edges if graph[e.source][e.target].get("type_checking_only", False))
    return Cycle(
        modules=modules,
        edges=tuple(edges),
        type_checking_edges=guarded,
        deferred_edges=sum(1 for e in edges if e.deferred),
        import_time=_has_eager_cycle(graph, component_set, edges),
    )


def _edges_within(graph: nx.DiGraph, modules: tuple[str, ...]) -> list[CycleEdge]:
    """Every edge between two of `modules`, sorted by source then target."""
    members = set(modules)
    edges = [_cycle_edge(graph, u, v) for u in modules for v in graph.successors(u) if v in members]
    edges.sort(key=lambda e: (e.source, e.target))
    return edges


def _cycle_edge(graph: nx.DiGraph, source: str, target: str) -> CycleEdge:
    data = graph[source][target]
    return CycleEdge(
        source=source,
        target=target,
        lines=tuple(data.get("lines", ())),
        path=graph.graph.get("relative_paths", {}).get(source, ""),
        deferred=bool(data.get("deferred", False)),
        kinds=tuple(data.get("kinds", ())),
        call_lines=tuple(data.get("call_lines", ())),
        names=data.get("names"),
    )
