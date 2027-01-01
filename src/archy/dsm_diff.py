"""Diff two DSMs by module name.

archy:owns        diff_dsm
archy:mirrored-by diff_dsm -> archy.cli_graph, archy.dsm, archy.mcp_runs_graph,
                  archy.simulate, bench.simulate_match
"""

from __future__ import annotations

from collections.abc import Iterable

import networkx as nx

from archy.dsm_models import DSM, DSMCell, DSMDiff, DSMEdgeName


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
        unparsed_files=after.unparsed_files,
        unreadable_dirs=after.unreadable_dirs,
        base_unparsed_files=before.unparsed_files,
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
