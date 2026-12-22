"""The longest import chain behind `depth`, and the imports that hold it up (#1721).

`score` reports `max_depth` as a number. This says which chain sets it, how many
chains tie, and a smallest set of imports without which no chain that long is
left. It states facts and names no remedy: how to remove an import, or whether
to, is not something an import graph knows.

Depth is measured as `score.compute_depth` measures it, over the graph with each
import cycle collapsed to one step. A "link" is therefore an import between two
steps; imports inside a cycle are not candidates for the cut.

archy:owns        ChainHop, ChainLink, ChainStep, DepthChain, DepthCut, find_depth_chain
archy:mirrored-by DepthChain -> archy.cli_history, archy.cli_render_depth,
                  archy.cli_render_history, archy.diff, archy.mcp_payloads,
                  find_depth_chain -> archy.cli_history, archy.mcp_runs_check,
                  archy.mcp_runs_diff
"""

from __future__ import annotations

from collections.abc import Mapping
from itertools import pairwise

import networkx as nx
from pydantic import BaseModel, ConfigDict, computed_field

from archy.path_kinds import is_test_path

MAX_LISTED_CUT = 10
"""A larger cut is counted and not listed: it is no longer something to act on."""

MAX_STEP_MODULES = 5
"""How many members of a cycle step are named; `size` gives the true count."""


class ChainLink(BaseModel):
    """One import statement's edge between two modules."""

    model_config = ConfigDict(frozen=True)

    source: str
    target: str
    lines: tuple[int, ...] = ()
    # What the link takes from `target`, None when unknown (#1720).
    names: tuple[str, ...] | None = None


class ChainStep(BaseModel):
    """One module, or one import cycle collapsed to a step."""

    model_config = ConfigDict(frozen=True)

    modules: tuple[str, ...]
    size: int = 1


class ChainHop(BaseModel):
    """What joins one step of the chain to the next: one of the `imports` edges."""

    model_config = ConfigDict(frozen=True)

    link: ChainLink
    imports: int = 1


class DepthCut(BaseModel):
    """A smallest set of imports without which no longest chain is left."""

    model_config = ConfigDict(frozen=True)

    size: int
    depth_after: int
    # Empty when `size` is over `MAX_LISTED_CUT`.
    imports: tuple[ChainLink, ...] = ()

    # computed_field, not @property: FastMCP sends model_dump(), which drops a
    # plain property.
    @computed_field  # type: ignore[prop-decorator]
    @property
    def no_single_link(self) -> bool:
        return self.size > 1


class DepthChain(BaseModel):
    model_config = ConfigDict(frozen=True)

    depth: int
    ties: int
    test_rooted: bool
    test_rooted_ties: int
    # True when a longest chain goes through a cycle, whose imports were not tried.
    through_cycle: bool
    steps: tuple[ChainStep, ...]
    hops: tuple[ChainHop, ...]
    cut: DepthCut


def _distances(order: list[int], succ: Mapping[int, list[int]]) -> tuple[dict, dict]:
    """Each step's longest path from a start and to an end; `order` is topological."""
    head = dict.fromkeys(order, 0)
    for n in order:
        for m in succ[n]:
            head[m] = max(head[m], head[n] + 1)
    tail = dict.fromkeys(order, 0)
    for n in reversed(order):
        tail[n] = max((tail[m] + 1 for m in succ[n]), default=0)
    return head, tail


class _Levels:
    """The condensation with each step's distance to both ends of a longest chain."""

    def __init__(self, graph: nx.DiGraph) -> None:
        self.graph = graph
        condensation = nx.condensation(graph)
        self.members: dict[int, tuple[str, ...]] = {
            n: tuple(sorted(data["members"])) for n, data in condensation.nodes(data=True)
        }
        order = list(nx.topological_sort(condensation))
        self._all_succ = {
            n: sorted(condensation.successors(n), key=self.members.__getitem__) for n in order
        }
        self.head, self.tail = _distances(order, self._all_succ)
        self.depth = max(self.head.values(), default=0)
        # Only the steps and links that lie on some longest chain.
        self.order = [n for n in order if self.head[n] + self.tail[n] == self.depth]
        self.succ = {
            n: [m for m in self._all_succ[n] if self.head[n] + 1 + self.tail[m] == self.depth]
            for n in self.order
        }
        self.starts = sorted(
            (n for n in self.order if self.head[n] == 0), key=self.members.__getitem__
        )

    def links(self, source_step: int, target_step: int) -> list[ChainLink]:
        """The module imports from one step into another, in name order."""
        targets = set(self.members[target_step])
        found = []
        for source in self.members[source_step]:
            for target in sorted(t for t in self.graph.successors(source) if t in targets):
                data = self.graph.edges[source, target]
                found.append(
                    ChainLink(
                        source=source,
                        target=target,
                        lines=tuple(data.get("lines", ())),
                        names=data.get("names"),
                    )
                )
        return found

    def longest_without(self, removed: set[tuple[int, int]]) -> int:
        """Depth of the condensation with the `removed` step links deleted."""
        tail = dict.fromkeys(self._all_succ, 0)
        for n in reversed(list(self._all_succ)):
            tail[n] = max(
                (tail[m] + 1 for m in self._all_succ[n] if (n, m) not in removed), default=0
            )
        return max(tail.values(), default=0)


def _is_test_step(modules: tuple[str, ...], paths: Mapping[str, str]) -> bool:
    return all(is_test_path(paths.get(m, "")) for m in modules)


def _count_chains(levels: _Levels) -> dict[int, int]:
    """How many longest chains run from each step to an end."""
    count: dict[int, int] = {}
    for n in reversed(levels.order):
        count[n] = sum(count[m] for m in levels.succ[n]) if levels.succ[n] else 1
    return count


def _one_chain(levels: _Levels) -> list[int]:
    chain = [levels.starts[0]]
    while levels.succ[chain[-1]]:
        chain.append(levels.succ[chain[-1]][0])
    return chain


def _flow_network(
    levels: _Levels, links: Mapping[tuple[int, int], list[ChainLink]], paths: Mapping[str, str]
) -> nx.DiGraph:
    """The longest-chain links as capacities: fewest imports, then fewest written in tests."""
    # One import outweighs every test-written import together, so size stays first.
    scale = 1 + sum(len(found) for found in links.values())
    flow = nx.DiGraph()
    for (n, m), found in links.items():
        in_tests = sum(is_test_path(paths.get(link.source, "")) for link in found)
        flow.add_edge(n, m, capacity=scale * len(found) + in_tests)
    # No capacity attribute means unbounded: a chain's two ends are never cut.
    flow.add_edges_from(("source", n) for n in levels.starts)
    flow.add_edges_from((n, "sink") for n in levels.order if levels.tail[n] == 0)
    return flow


def _smallest_cut(levels: _Levels, paths: Mapping[str, str]) -> DepthCut:
    """A minimum cut of the longest-chain links."""
    links = {(n, m): levels.links(n, m) for n in levels.order for m in levels.succ[n]}
    _, (reachable, _rest) = nx.minimum_cut(_flow_network(levels, links, paths), "source", "sink")
    cut = [(n, m) for n, m in links if n in reachable and m not in reachable]
    imports = sorted(
        (link for pair in cut for link in links[pair]), key=lambda x: (x.source, x.target)
    )
    return DepthCut(
        size=len(imports),
        depth_after=levels.longest_without(set(cut)),
        imports=tuple(imports) if len(imports) <= MAX_LISTED_CUT else (),
    )


def _step(members: tuple[str, ...]) -> ChainStep:
    return ChainStep(modules=members[:MAX_STEP_MODULES], size=len(members))


def _hop(levels: _Levels, source_step: int, target_step: int) -> ChainHop:
    found = levels.links(source_step, target_step)
    return ChainHop(link=found[0], imports=len(found))


def find_depth_chain(graph: nx.DiGraph) -> DepthChain | None:
    """One longest chain of `graph` and its cut, or None when depth is 0."""
    if graph.number_of_edges() == 0:
        return None
    levels = _Levels(graph)
    if levels.depth == 0:
        return None
    paths: Mapping[str, str] = graph.graph.get("relative_paths", {})
    count = _count_chains(levels)
    chain = _one_chain(levels)
    return DepthChain(
        depth=levels.depth,
        ties=sum(count[n] for n in levels.starts),
        test_rooted=_is_test_step(levels.members[chain[0]], paths),
        test_rooted_ties=sum(
            count[n] for n in levels.starts if _is_test_step(levels.members[n], paths)
        ),
        through_cycle=any(len(levels.members[n]) > 1 for n in levels.order),
        steps=tuple(_step(levels.members[n]) for n in chain),
        hops=tuple(_hop(levels, a, b) for a, b in pairwise(chain)),
        cut=_smallest_cut(levels, paths),
    )
