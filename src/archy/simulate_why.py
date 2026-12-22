"""Why a score axis did not move under a simulated edge delta (#1724).

Every reason here is a fact computed from the two graphs. Where the computation
establishes none, the axis gets no entry: a guessed reason is worse than a bare
`+0.000`.

archy:owns        UnmovedAxis, explain_unmoved
"""

from __future__ import annotations

from collections.abc import Sequence

import networkx as nx
from pydantic import BaseModel, ConfigDict

from archy.cycles import find_cycles
from archy.instability import without_self_imports
from archy.score import Score

# Below this, two floats are the same number and not a small movement.
_EXACT = 1e-12


class UnmovedAxis(BaseModel):
    """A score axis whose delta reads 0.000, and what the computation says about it."""

    model_config = ConfigDict(frozen=True)

    axis: str
    reason: str


Edges = Sequence[tuple[str, str]]


def explain_unmoved(
    before: nx.DiGraph,
    after: nx.DiGraph,
    *,
    added: Edges,
    removed: Edges,
    before_score: Score,
    after_score: Score,
) -> tuple[UnmovedAxis, ...]:
    """A reason for each axis whose delta rounds to 0.000 and has an established one."""
    out: list[UnmovedAxis] = []
    for axis in ("modularity", "acyclicity", "depth", "equality", "complexity"):
        delta = getattr(after_score, axis) - getattr(before_score, axis)
        if round(delta, 3) != 0:
            continue
        if not added and not removed:
            reason = "the delta changes no import edge of the graph"
        elif abs(delta) > _EXACT:
            reason = f"it did move, by {delta:+.1e}, which rounds to 0.000"
        elif axis == "complexity":
            reason = (
                "it is computed from the branches inside functions, "
                "which adding or removing imports does not change"
            )
        elif axis == "acyclicity":
            reason = _acyclicity_reason(before, after)
        elif all(source == target for source, target in (*added, *removed)):
            reason = "only self-imports changed, which this axis ignores"
        elif axis == "depth":
            reason = _depth_reason(
                before,
                after,
                added=added,
                removed=removed,
                longest=after_score.inputs.max_depth,
            )
        elif axis == "equality":
            reason = _equality_reason(before, after)
        else:
            reason = None  # Modularity: equal Q on a changed graph has no one cause.
        if reason:
            out.append(UnmovedAxis(axis=axis, reason=reason))
    return tuple(out)


def _in_cycles(graph: nx.DiGraph) -> set[str]:
    return {m for cycle in find_cycles(graph, min_size=2) for m in cycle.modules}


def _acyclicity_reason(before: nx.DiGraph, after: nx.DiGraph) -> str | None:
    old, new = _in_cycles(before), _in_cycles(after)
    if old == new:
        if not old:
            return "no module is in a cycle, before or after"
        return f"the set of modules in cycles is the same before and after ({len(old)})"
    if len(old) == len(new):
        return f"{len(old)} module(s) are in cycles before and after, but not the same ones"
    return None


def _equality_reason(before: nx.DiGraph, after: nx.DiGraph) -> str | None:
    old = dict(without_self_imports(before).out_degree())
    new = dict(without_self_imports(after).out_degree())
    if old == new:
        return "every module imports as many other modules as it did before"
    if sorted(old.values()) == sorted(new.values()):
        return (
            "import counts moved between modules, but the list of counts across modules is the same"
        )
    return None


def _links(n: int) -> str:
    return f"{n} link" if n == 1 else f"{n} links"


def _longest_through(graph: nx.DiGraph, edges: Edges) -> list[int]:
    """For each edge between two cycle groups, the longest chain that uses it.

    An edge inside one group is not a link of any chain, so it has no entry.
    """
    dag = nx.condensation(graph)
    group = dag.graph["mapping"]
    order = list(nx.topological_sort(dag))
    into = dict.fromkeys(order, 0)
    for node in order:
        for succ in dag.successors(node):
            into[succ] = max(into[succ], into[node] + 1)
    out_of = dict.fromkeys(order, 0)
    for node in reversed(order):
        for succ in dag.successors(node):
            out_of[node] = max(out_of[node], out_of[succ] + 1)
    return [into[group[u]] + 1 + out_of[group[v]] for u, v in edges if group[u] != group[v]]


def _depth_reason(
    before: nx.DiGraph, after: nx.DiGraph, *, added: Edges, removed: Edges, longest: int
) -> str:
    """`longest` is the longest chain of both graphs: depth did not move."""
    if longest == 0:
        return "the longest import chain has 0 links, before and after"
    parts: list[str] = []
    if removed:
        if longest in _longest_through(before, removed):
            parts.append(
                "a removed import was on a longest chain, but the new graph still has "
                f"a chain of {_links(longest)}"
            )
        else:
            parts.append(f"no removed import was on a longest chain ({_links(longest)})")
    if added:
        through = _longest_through(after, added)
        if not through:
            parts.append("every added import is inside a cycle, which depth counts as one step")
        elif max(through) == longest:
            parts.append(
                f"an added import is on a chain of {_links(longest)}, "
                "as long as the longest and no longer"
            )
        else:
            parts.append(
                f"the longest chain through an added import has {_links(max(through))}, "
                f"short of the longest ({longest})"
            )
    return "; ".join(parts)
