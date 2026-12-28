"""Why a score axis did not move under a simulated edge delta (#1724).

Every reason here is a fact computed from the two graphs. Where the computation
establishes none, the axis gets no entry: a guessed reason is worse than a bare
`+0.000`.

archy:owns        Change, UnmovedAxis, explain_unmoved
archy:mirrored-by UnmovedAxis -> archy.simulate, archy.simulate_models
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import NamedTuple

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


class Change(NamedTuple):
    """The graph and score on both sides of a simulated delta, and what it changed."""

    before: nx.DiGraph
    after: nx.DiGraph
    added: Edges
    removed: Edges
    before_score: Score
    after_score: Score


def explain_unmoved(change: Change) -> tuple[UnmovedAxis, ...]:
    """A reason for each axis whose delta rounds to 0.000 and has an established one."""
    out: list[UnmovedAxis] = []
    for axis in ("modularity", "acyclicity", "depth", "equality", "complexity"):
        delta = getattr(change.after_score, axis) - getattr(change.before_score, axis)
        if round(delta, 3) == 0 and (reason := _reason(change, axis, delta)):
            out.append(UnmovedAxis(axis=axis, reason=reason))
    return tuple(out)


def _reason(change: Change, axis: str, delta: float) -> str | None:
    if not change.added and not change.removed:
        return "the delta changes no import edge of the graph"
    if abs(delta) > _EXACT:
        return f"it did move, by {delta:+.1e}, which rounds to 0.000"
    if axis == "complexity":
        return (
            "it is computed from the branches inside functions, "
            "which adding or removing imports does not change"
        )
    if axis == "acyclicity":
        return _acyclicity_reason(change)
    if all(source == target for source, target in (*change.added, *change.removed)):
        return "only self-imports changed, which this axis ignores"
    # Modularity has no entry: equal Q on a changed graph has no one cause.
    explain = {"depth": _depth_reason, "equality": _equality_reason}.get(axis)
    return explain(change) if explain else None


def _in_cycles(graph: nx.DiGraph) -> set[str]:
    return {m for cycle in find_cycles(graph, min_size=2) for m in cycle.modules}


def _acyclicity_reason(change: Change) -> str | None:
    old, new = _in_cycles(change.before), _in_cycles(change.after)
    if old == new:
        if not old:
            return "no module is in a cycle, before or after"
        return f"the set of modules in cycles is the same before and after ({len(old)})"
    if len(old) == len(new):
        return f"{len(old)} module(s) are in cycles before and after, but not the same ones"
    return None


def _equality_reason(change: Change) -> str | None:
    old = dict(without_self_imports(change.before).out_degree())
    new = dict(without_self_imports(change.after).out_degree())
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
    into = _longest_to_each(order, dag.predecessors)
    out_of = _longest_to_each(order[::-1], dag.successors)
    return [into[group[u]] + 1 + out_of[group[v]] for u, v in edges if group[u] != group[v]]


def _longest_to_each(order: list[int], before: Callable[[int], Iterable[int]]) -> dict[int, int]:
    """Links on the longest chain reaching each node; `order` lists `before(n)` ahead of `n`."""
    links: dict[int, int] = {}
    for node in order:
        links[node] = max((links[n] + 1 for n in before(node)), default=0)
    return links


def _depth_reason(change: Change) -> str:
    longest = change.after_score.inputs.max_depth  # both graphs': depth did not move
    if longest == 0:
        return "the longest import chain has 0 links, before and after"
    parts: list[str] = []
    if change.removed:
        parts.append(_removed_part(change, longest))
    if change.added:
        parts.append(_added_part(change, longest))
    return "; ".join(parts)


def _removed_part(change: Change, longest: int) -> str:
    if longest in _longest_through(change.before, change.removed):
        return (
            "a removed import was on a longest chain, but the new graph still has "
            f"a chain of {_links(longest)}"
        )
    return f"no removed import was on a longest chain ({_links(longest)})"


def _added_part(change: Change, longest: int) -> str:
    through = _longest_through(change.after, change.added)
    if not through:
        return "every added import is inside a cycle, which depth counts as one step"
    if max(through) == longest:
        return (
            f"an added import is on a chain of {_links(longest)}, "
            "as long as the longest and no longer"
        )
    return (
        f"the longest chain through an added import has {_links(max(through))}, "
        f"short of the longest ({longest})"
    )
