"""Lay out the DSM axis: the three `group_by` partitions of an import graph.

archy:owns        group_by_topological
"""

from __future__ import annotations

import networkx as nx

from archy.communities import greedy_communities
from archy.dsm_fas import back_edge_order
from archy.dsm_models import DSMGroup


def _scc_condensation(graph: nx.DiGraph) -> tuple[list[set[str]], nx.DiGraph]:
    sccs = [set(comp) for comp in nx.strongly_connected_components(graph)]
    cond = nx.condensation(graph, scc=sccs)
    return sccs, cond


def group_by_topological(graph: nx.DiGraph) -> list[DSMGroup]:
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
        members = back_edge_order(graph, sccs[scc_idx])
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
    communities = greedy_communities(graph)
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


GROUPERS = {
    "community": _group_by_community,
    "layer": _group_by_layer,
    "topological": group_by_topological,
}


def _longest_path_depths(cond: nx.DiGraph) -> dict[int, int]:
    depth: dict[int, int] = dict.fromkeys(cond.nodes(), 0)
    for scc_idx in nx.topological_sort(cond):
        for pred in cond.predecessors(scc_idx):
            if depth[pred] + 1 > depth[scc_idx]:
                depth[scc_idx] = depth[pred] + 1
    return depth
