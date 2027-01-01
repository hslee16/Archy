"""The longest import chain behind `depth` (#1721).

`score` reports `max_depth` as a number. This says which chain sets it, how many
chains tie and how many of those start in a test. It does not say which imports
to remove: a minimum cut was tried and judged not to be a reasonable refactor
often enough to show (docs/research/DEPTH_CHAIN_RESULT.md).

Depth is measured as `score.compute_depth` measures it, over the graph with each
import cycle collapsed to one step, so a link is an import between two steps.

archy:owns        ChainHop, ChainLink, ChainStep, DepthChain, find_depth_chain
archy:mirrored-by DepthChain -> archy.cli_render_depth, archy.cli_render_history,
                  archy.diff, archy.mcp_payloads,
                  find_depth_chain -> archy.cli_history, archy.mcp_runs_check,
                  archy.mcp_runs_diff
"""

from __future__ import annotations

from collections.abc import Mapping
from itertools import pairwise

import networkx as nx
from pydantic import BaseModel, ConfigDict, Field, computed_field

from archy.path_kinds import is_test_path

MAX_STEP_MODULES = 5
"""How many members of a cycle step are named; `size` gives the true count."""


SHOWN_STEPS = 30
SHOWN_STEP_MODULES = 10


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

    @computed_field
    @property
    def modules_omitted(self) -> int:
        return max(0, self.size - len(self.modules))


class ChainHop(BaseModel):
    """What joins one step of the chain to the next: one of the `imports` edges."""

    model_config = ConfigDict(frozen=True)

    link: ChainLink
    imports: int = 1


class DepthChain(BaseModel):
    model_config = ConfigDict(frozen=True)

    depth: int
    ties: int
    test_rooted: bool
    test_rooted_ties: int
    steps: tuple[ChainStep, ...]
    hops: tuple[ChainHop, ...]
    # (steps, hops) before `shortened` cut them.
    uncut: tuple[int, int] | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def steps_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[0] - len(self.steps)

    @computed_field
    @property
    def hops_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[1] - len(self.hops)

    def shortened(self) -> DepthChain:
        """The MCP answer (#1970): the chain's start, and how much is left."""
        steps = tuple(
            step.model_copy(update={"modules": step.modules[:SHOWN_STEP_MODULES]})
            for step in self.steps[:SHOWN_STEPS]
        )
        return self.model_copy(
            update={
                "steps": steps,
                "hops": self.hops[: max(0, len(steps) - 1)],
                "uncut": (len(self.steps), len(self.hops)),
            }
        )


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
        all_succ = {
            n: sorted(condensation.successors(n), key=self.members.__getitem__) for n in order
        }
        self.head, self.tail = _distances(order, all_succ)
        self.depth = max(self.head.values(), default=0)
        # Only the steps and links that lie on some longest chain.
        self.order = [n for n in order if self.head[n] + self.tail[n] == self.depth]
        self.succ = {
            n: [m for m in all_succ[n] if self.head[n] + 1 + self.tail[m] == self.depth]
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


def _step(members: tuple[str, ...]) -> ChainStep:
    return ChainStep(modules=members[:MAX_STEP_MODULES], size=len(members))


def _hop(levels: _Levels, source_step: int, target_step: int) -> ChainHop:
    found = levels.links(source_step, target_step)
    return ChainHop(link=found[0], imports=len(found))


def find_depth_chain(graph: nx.DiGraph) -> DepthChain | None:
    """One longest chain of `graph` and how many tie, or None when depth is 0."""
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
        steps=tuple(_step(levels.members[n]) for n in chain),
        hops=tuple(_hop(levels, a, b) for a, b in pairwise(chain)),
    )
