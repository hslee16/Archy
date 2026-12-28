"""The candidate depth measures of docs/research/DEPTH_CYCLES_PREREG.md, and the
statistics its gates use. Pure functions of a graph; `bench/depth_cycles.py` runs them.

archy:owns        Realisable, Weighted, depth_score, pearson, ranks, realisable,
                  recalibrated_midpoint, size_weighted, spearman, today
archy:mirrored-by realisable -> bench.depth_cycles, bench.depth_cycles_report,
                  size_weighted -> bench.depth_cycles, bench.depth_cycles_report
"""

from __future__ import annotations

import statistics
from collections.abc import Callable, Iterator
from itertools import count

import networkx as nx  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict

from archy.score import compute_depth

MIDPOINT = 8.0

# The "chain found (at least)" column of #2083, frozen: not searched again.
FOUND_CHAIN = {
    "msgspec": 6,
    "pygments": 8,
    "boto3": 9,
    "archy": 10,
    "click": 11,
    "starlette": 12,
    "requests": 12,
    "fastapi": 13,
    "datasette": 13,
    "httpx": 15,
    "anyio": 15,
    "mkdocs": 16,
    "botocore": 18,
    "flask": 19,
    "pytest": 21,
    "setuptools": 21,
    "mypy": 30,
    "rich": 31,
    "scrapy": 31,
    "scikit-learn": 34,
    "aiohttp": 34,
    "ansible": 44,
    "pydantic": 45,
    "django": 69,
    "sqlalchemy": 75,
    "home-assistant": 91,
    "dagster": 178,
    "pytorch": 282,
}
# The `max_depth` column beside it, to catch a corpus that drifted.
RECORDED_DEPTH = {
    "msgspec": 1,
    "pygments": 8,
    "boto3": 7,
    "archy": 10,
    "click": 3,
    "starlette": 4,
    "requests": 6,
    "fastapi": 5,
    "datasette": 9,
    "httpx": 4,
    "anyio": 5,
    "mkdocs": 5,
    "botocore": 15,
    "flask": 2,
    "pytest": 9,
    "setuptools": 15,
    "mypy": 20,
    "rich": 4,
    "scrapy": 7,
    "scikit-learn": 28,
    "aiohttp": 3,
    "ansible": 20,
    "pydantic": 5,
    "django": 22,
    "sqlalchemy": 12,
    "home-assistant": 14,
    "dagster": 9,
    "pytorch": 20,
}


class Weighted(BaseModel):
    """Candidate A: the heaviest path through the condensation."""

    model_config = ConfigDict(frozen=True)

    value: int
    components: tuple[tuple[str, ...], ...]

    @property
    def modules(self) -> tuple[str, ...]:
        return tuple(m for component in self.components for m in component)


class Realisable(BaseModel):
    """Candidate B: a real chain that crosses each cycle by a shortest route."""

    model_config = ConfigDict(frozen=True)

    value: int
    chain: tuple[str, ...]
    # `chain` cut by component, with each component's size.
    steps: tuple[tuple[str, ...], ...]
    sizes: tuple[int, ...]

    @property
    def between(self) -> int:
        return max(len(self.steps) - 1, 0)

    @property
    def inside(self) -> int:
        return self.value - self.between


def _components(graph: nx.DiGraph) -> tuple[list[str], list[list[int]], list[list[int]]]:
    """Module names sorted, their successor lists, and the components sinks first.

    Everything downstream walks in this order, so a value and the chain shown for it
    do not depend on how the graph was built.
    """
    names = sorted(graph)
    index = {name: i for i, name in enumerate(names)}
    successors = [sorted(index[s] for s in graph.successors(n) if s != n) for n in names]
    plain = nx.DiGraph()
    plain.add_nodes_from(range(len(names)))
    plain.add_edges_from((i, s) for i, row in enumerate(successors) for s in row)
    # Tarjan emits a component only after every component it reaches.
    return names, successors, [sorted(c) for c in nx.strongly_connected_components(plain)]


def _heaviest(
    successors: list[list[int]], components: list[list[int]]
) -> tuple[list[int], list[int | None]]:
    """For each component, the heaviest path from it and the component it goes to next."""
    home = {node: c for c, members in enumerate(components) for node in members}
    best: list[int] = []
    then: list[int | None] = []
    for c, members in enumerate(components):
        below = sorted({home[s] for n in members for s in successors[n]} - {c})
        nxt = max(below, key=lambda d: best[d], default=None)
        best.append(len(members) + (best[nxt] if nxt is not None else 0))
        then.append(nxt)
    return best, then


def size_weighted(graph: nx.DiGraph) -> Weighted:
    names, successors, components = _components(graph)
    if not components:
        return Weighted(value=0, components=())
    best, then = _heaviest(successors, components)
    at: int | None = max(range(len(components)), key=lambda c: best[c])
    value = best[at] - 1
    path = []
    while at is not None:
        path.append(tuple(names[n] for n in components[at]))
        at = then[at]
    return Weighted(value=value, components=tuple(path))


def _by_worth(worth: list[int]) -> list[tuple[int, int]]:
    """`(worth, bits of the modules worth that much)`, the highest first."""
    masks: dict[int, int] = {}
    for i, value in enumerate(worth):
        masks[value] = masks.get(value, 0) | (1 << i)
    return sorted(masks.items(), reverse=True)


def _arrivals(inner: list[list[int]]) -> Iterator[tuple[int, list[int]]]:
    """Each distance, with the bits of the modules first reached at it from each module.

    Breadth-first from every module at once, one bit per destination, so a distance
    is the round in which the bit first arrives.
    """
    reach = [1 << i for i in range(len(inner))]
    for distance in count(1):
        following = [_reached(reach, i, row) for i, row in enumerate(inner)]
        if following == reach:
            return
        yield distance, [seen & ~old for seen, old in zip(following, reach, strict=True)]
        reach = following


def _within(members: list[int], successors: list[list[int]]) -> list[list[int]]:
    """Each member's successors inside the cycle, numbered by place in `members`."""
    local = {node: i for i, node in enumerate(members)}
    return [[local[s] for s in successors[node] if s in local] for node in members]


def _farthest(
    members: list[int], successors: list[list[int]], worth: list[int]
) -> tuple[list[int], list[int]]:
    """For each module of one cycle, the largest `distance + worth` and where it is."""
    levels = _by_worth(worth)
    best = list(worth)
    target = list(range(len(members)))
    for distance, arrived in _arrivals(_within(members, successors)):
        for i, new in enumerate(arrived):
            if better := _worthier(new, distance, levels, best[i]):
                best[i], target[i] = better
    return best, target


def _reached(reach: list[int], start: int, row: list[int]) -> int:
    seen = reach[start]
    for s in row:
        seen |= reach[s]
    return seen


def _worthier(
    new: int, distance: int, levels: list[tuple[int, int]], beat: int
) -> tuple[int, int] | None:
    """The best `(distance + worth, module)` in `new` over `beat`; levels high first."""
    if not new:
        return None
    for value, mask in levels:
        if distance + value <= beat:
            return None
        if hit := new & mask:
            return distance + value, (hit & -hit).bit_length() - 1
    return None


def _shortest_route(
    start: int, end: int, within: set[int], successors: list[list[int]]
) -> list[int]:
    parent = {start: start}
    frontier = [start]
    while end not in parent:
        following = []
        for node, s in ((n, s) for n in frontier for s in successors[n]):
            if s in within and s not in parent:
                parent[s] = node
                following.append(s)
        frontier = following
    route = [end]
    while route[-1] != start:
        route.append(parent[route[-1]])
    return route[::-1]


class _CycleRoutes(BaseModel):
    """For each module, the longest chain that starts by entering its component there."""

    model_config = ConfigDict(frozen=True)

    length: tuple[int, ...]
    # The module the chain leaves that component from, and the one it enters next.
    end: tuple[int, ...]
    onward: tuple[int | None, ...]


def _chains(successors: list[list[int]], components: list[list[int]]) -> _CycleRoutes:
    home = {node: c for c, members in enumerate(components) for node in members}
    best = [0] * len(successors)
    end = [0] * len(successors)
    out: list[int | None] = [None] * len(successors)
    for c, members in enumerate(components):
        leaving = [
            max((s for s in successors[n] if home[s] != c), key=best.__getitem__, default=None)
            for n in members
        ]
        worth = [0 if nxt is None else 1 + best[nxt] for nxt in leaving]
        values, targets = (
            (worth, [0]) if len(members) == 1 else _farthest(members, successors, worth)
        )
        for i, node in enumerate(members):
            best[node] = values[i]
            end[node] = members[targets[i]]
            out[node] = leaving[targets[i]]
    return _CycleRoutes(length=tuple(best), end=tuple(end), onward=tuple(out))


def realisable(graph: nx.DiGraph) -> Realisable:
    names, successors, components = _components(graph)
    if not components:
        return Realisable(value=0, chain=(), steps=(), sizes=())
    home = {node: c for c, members in enumerate(components) for node in members}
    chains = _chains(successors, components)
    at: int | None = max(range(len(names)), key=lambda n: (chains.length[n], -n))
    value = chains.length[at]
    steps: list[tuple[str, ...]] = []
    sizes: list[int] = []
    while at is not None:
        members = components[home[at]]
        route = _shortest_route(at, chains.end[at], set(members), successors)
        steps.append(tuple(names[n] for n in route))
        sizes.append(len(members))
        at = chains.onward[at]
    chain = tuple(name for step in steps for name in step)
    return Realisable(value=value, chain=chain, steps=tuple(steps), sizes=tuple(sizes))


def today(graph: nx.DiGraph) -> int:
    return compute_depth(graph)[1]


MEASURES: dict[str, Callable[[nx.DiGraph], int]] = {
    "today": today,
    "A": lambda g: size_weighted(g).value,
    "B": lambda g: realisable(g).value,
}


def depth_score(value: float, midpoint: float = MIDPOINT) -> float:
    return 1.0 / (1 + value / midpoint)


def recalibrated_midpoint(today_values: list[int], weighted_values: list[int]) -> float:
    """The midpoint giving A's median depth score today's median (A2)."""
    wanted = statistics.median(depth_score(v) for v in today_values)
    low, high = 1e-6, 1e9
    for _ in range(200):
        middle = (low + high) / 2
        got = statistics.median(depth_score(v, middle) for v in weighted_values)
        low, high = (middle, high) if got < wanted else (low, middle)
    return (low + high) / 2


def ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=values.__getitem__)
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return out


def pearson(xs: list[float], ys: list[float]) -> float:
    return statistics.correlation(xs, ys)


def spearman(xs: list[float], ys: list[float]) -> float:
    return pearson(ranks(xs), ranks(ys))
