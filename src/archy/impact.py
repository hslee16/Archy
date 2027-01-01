"""Blast-radius analysis: which internal modules depend on a changed set?

Given an import graph and a list of changed file paths, find the modules
that transitively *depend on* the changes. Useful as an agent-side
"who do I break if I edit this?" check before refactoring or removing
a module.

Resolution is graph-driven: each internal node carries a `path` attribute
(absolute path on disk), so a changed file maps to a qualname only if
that file participates in the discovered graph. Files outside the graph
(non-Python, gitignored, excluded by archy.yaml, top-level scripts not
in any package) are reported as `unresolved` rather than silently
dropped, so callers can tell why a file produced no impact.

archy:owns        CausalChain, CausalHop, Impact, OpaqueSite, find_impact,
                  opaque_sites_in, opaque_sites_outside
archy:mirrored-by Impact -> archy.cli_render_graph, archy.mcp_runs_graph,
                  OpaqueSite -> archy.affected, archy.cli_render_graph,
                  find_impact -> archy.cli_graph, archy.mcp_runs_graph
"""

from __future__ import annotations

import os
from itertools import pairwise
from pathlib import Path

import networkx as nx
from pydantic import BaseModel, ConfigDict, Field, computed_field

from archy.coupling import CoChangeHint
from archy.graph_hints import suggest_files
from archy.graph_models import UnresolvedHint
from archy.reach import with_package_init_edges
from archy.scan_caveats import scan_caveats

DEFAULT_MAX_CHAINS = 20
# Impacted modules the MCP answer lists unless asked for more (#1970).
DEFAULT_MAX_IMPACTED = 100
MAX_OPAQUE_SITES = 20

# What an empty result does and does not license. Names the constructs the
# graph cannot see so the sentence is falsifiable: a reader can check the
# repository for any of them with `rg` instead of trusting a bare zero.
RUNTIME_EDGES_CAVEAT = (
    "archy cannot see edges built at runtime: importlib.import_module / __import__ given a "
    "computed or relative name, entry points and plugin registries, "
    "Django INSTALLED_APPS, pytest plugins, config-driven dispatch, module "
    "__getattr__ hooks, string-keyed factories. Search for those with rg "
    "before deleting."
)
OPAQUE_OUTSIDE_CAVEAT = (
    "This static selection is a lower bound: runtime imports outside it may reach "
    "the changed modules and hide additional dependents."
)
STATIC_ONLY_CAVEAT = (
    "Empty means no statically resolvable import or call edge reaches the "
    "changed module(s); it does not mean safe to remove. "
) + RUNTIME_EDGES_CAVEAT


class OpaqueSite(BaseModel):
    """An `import_module` / `__import__` call whose target archy cannot read."""

    model_config = ConfigDict(frozen=True)

    module: str
    path: str
    line: int
    function: str | None = None
    prefix: str | None = None


class CausalHop(BaseModel):
    """One dependency edge, with source-file lines or an implicit-edge label."""

    model_config = ConfigDict(frozen=True)

    source: str
    target: str
    lines: tuple[int, ...]
    implicit: str | None = None


class CausalChain(BaseModel):
    """Why one impacted module is reachable from a changed module.

    `via` is the shortest import path from the impacted module to the
    changed module it depends on (`[impacted, ..., changed]`); `hops`
    carries the same path one edge at a time, with line numbers for written
    imports and an `implicit` label for package initialization. This is the
    "because" an agent should cite when it edits the changed module: the
    specific edges to preserve.
    """

    model_config = ConfigDict(frozen=True)

    impacted: str
    changed: str
    via: tuple[str, ...]
    hops: tuple[CausalHop, ...]


class Impact(BaseModel):
    model_config = ConfigDict(frozen=True)

    changed: tuple[str, ...]
    unresolved: tuple[str, ...]
    impacted: tuple[str, ...]
    unresolved_hints: tuple[UnresolvedHint, ...] = ()
    propagation_cost: float = 0.0
    chains: tuple[CausalChain, ...] = ()
    chains_omitted: int = 0
    # `len(impacted)` before `shortened` cut it.
    uncut: int | None = Field(default=None, exclude=True)
    # Behavioral (temporal) coupling the structural blast radius above cannot
    # see: modules that historically co-change with the edited set but have no
    # import/call edge to it (issue #131 consumed via co_change=True). Empty
    # unless requested and git history is available; `find_impact` never fills
    # it (it is git-free), the MCP layer attaches it.
    co_changed: tuple[CoChangeHint, ...] = ()
    # Runtime import calls inside `changed` or `impacted`: dependencies of
    # those modules that archy cannot see. A call elsewhere that loads a changed
    # module is not here. Capped, never silently.
    opaque_sites: tuple[OpaqueSite, ...] = ()
    opaque_sites_omitted: int = 0
    opaque_sites_outside: tuple[OpaqueSite, ...] = ()
    opaque_sites_outside_omitted: int = 0
    # Directories the scan could not list (#1032): dependents there are unseen.
    unreadable_dirs: tuple[str, ...] = ()
    # Files that did not parse cleanly (#1187): dependents through them may be unseen.
    unparsed_files: tuple[str, ...] = ()

    # `computed_field`, not a bare property: FastMCP sends `model_dump()`, which
    # drops a plain property, so the verdict would reach the CLI and not the agent.
    @computed_field
    @property
    def nothing_resolved(self) -> bool:
        """No file resolved to a module, so the empty blast radius answers nothing."""
        return bool(self.unresolved) and not self.changed

    @computed_field
    @property
    def opaque_sites_caveat(self) -> str | None:
        if self.opaque_sites_outside:
            return OPAQUE_OUTSIDE_CAVEAT
        return None

    # Present only when there is a zero to qualify.
    @computed_field
    @property
    def empty_caveat(self) -> str | None:
        if self.changed and not self.impacted:
            return STATIC_ONLY_CAVEAT
        return None

    @computed_field
    @property
    def impacted_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut - len(self.impacted)

    def shortened(self, keep: int) -> Impact:
        """`keep` impacted modules, those with a chain first, since `chains` is
        ranked closest-first; a negative `keep` is all of them."""
        if keep < 0:
            return self
        chained = [chain.impacted for chain in self.chains]
        with_chain = set(chained)
        kept = set([*chained, *(m for m in self.impacted if m not in with_chain)][:keep])
        return self.model_copy(
            update={
                "impacted": tuple(m for m in self.impacted if m in kept),
                "uncut": len(self.impacted),
            }
        )


def find_impact(
    graph: nx.DiGraph,
    files: list[Path],
    *,
    max_chains: int = DEFAULT_MAX_CHAINS,
) -> Impact:
    """Resolve `files` to qualnames and return everything that depends on them.

    `impacted` is the set of internal modules with a directed path to any
    changed module (via `nx.ancestors`, including implicit package
    initialization), minus the changed set itself.
    `propagation_cost` is `(|changed| + |impacted|) / N_internal`: the
    fraction of the project's internal module count that this edit set
    can reach (the two sets are disjoint by construction), a MacCormack-
    style blast-radius scalar. Output tuples are sorted for deterministic
    JSON.

    `chains` answers *why* each impacted module is in the blast radius: the
    shortest import path from it back to a changed module, with source-line
    citations or implicit-edge labels from the graph edges. The closest
    dependents (shortest paths) are the most directly coupled, so chains
    are ranked shortest-first and capped at `max_chains` (set negative for
    all); `chains_omitted` reports how many impacted modules were left out
    so the cap is never silent.
    """
    graph = with_package_init_edges(graph)
    changed, unresolved = _resolve_files(graph, files)
    impacted = _internal_dependents(graph, changed)

    internal_count = sum(1 for _, d in graph.nodes(data=True) if not d.get("external"))
    reachable = len(changed) + len(impacted)
    propagation_cost = (reachable / internal_count) if internal_count else 0.0

    chains, chains_omitted = _build_chains(graph, changed, impacted, max_chains)
    opaque_sites, opaque_sites_omitted = opaque_sites_in(graph, changed, impacted)
    outside, outside_omitted = opaque_sites_outside(graph, changed, impacted)

    return Impact(
        unreadable_dirs=scan_caveats(graph).unreadable_dirs,
        unparsed_files=scan_caveats(graph).unparsed_files,
        opaque_sites=opaque_sites,
        opaque_sites_omitted=opaque_sites_omitted,
        opaque_sites_outside=outside,
        opaque_sites_outside_omitted=outside_omitted,
        changed=tuple(sorted(changed)),
        unresolved=tuple(sorted(unresolved)),
        unresolved_hints=suggest_files(graph, sorted(unresolved)),
        impacted=tuple(sorted(impacted)),
        propagation_cost=propagation_cost,
        chains=chains,
        chains_omitted=chains_omitted,
    )


def _resolve_files(graph: nx.DiGraph, files: list[Path]) -> tuple[set[str], list[str]]:
    """The modules `files` name, and the ones that name none."""
    modules_at = _index_by_path(graph)
    found = [(f, modules_at.get(Path(os.path.realpath(f)), ())) for f in files]
    changed = {qualname for _, qualnames in found for qualname in qualnames}
    return changed, [str(f) for f, qualnames in found if not qualnames]


def _internal_dependents(graph: nx.DiGraph, changed: set[str]) -> set[str]:
    """Every internal module with a path to one of `changed`, not counting them."""
    ancestors = set().union(*(nx.ancestors(graph, q) for q in changed if q in graph))
    return {q for q in ancestors - changed if not graph.nodes[q].get("external")}


def opaque_sites_in(
    graph: nx.DiGraph, changed: set[str], dependents: set[str]
) -> tuple[tuple[OpaqueSite, ...], int]:
    """The unreadable runtime imports in these modules, and how many past the cap.

    `changed` is listed first, so the cap cannot push out the edited code's own.
    """
    sites = [
        OpaqueSite(module=name, path=graph.nodes[name]["path"], **site)
        for name in (*sorted(changed), *sorted(dependents - changed))
        if name in graph
        for site in graph.nodes[name].get("opaque_imports", ())
    ]
    return tuple(sites[:MAX_OPAQUE_SITES]), max(0, len(sites) - MAX_OPAQUE_SITES)


def opaque_sites_outside(
    graph: nx.DiGraph, changed: set[str], dependents: set[str]
) -> tuple[tuple[OpaqueSite, ...], int]:
    """Unreadable sites that may hide dependencies on the changed set.

    Prefix matches are ranked ahead of other sites, but no site is excluded
    on the basis of its prefix and no graph edge is added.
    """
    if not changed:
        return (), 0
    sites = [
        OpaqueSite(module=name, path=data["path"], **site)
        for name, data in sorted(graph.nodes(data=True))
        if name not in changed and name not in dependents and not data.get("external")
        for site in data.get("opaque_imports", ())
    ]

    def priority(site: OpaqueSite) -> bool:
        prefix = site.prefix
        return not (prefix and any(name.startswith(prefix) for name in changed))

    sites.sort(key=priority)
    return tuple(sites[:MAX_OPAQUE_SITES]), max(0, len(sites) - MAX_OPAQUE_SITES)


def _build_chains(
    graph: nx.DiGraph,
    changed: set[str],
    impacted: set[str],
    max_chains: int,
) -> tuple[tuple[CausalChain, ...], int]:
    """Shortest import path from each impacted module to a changed module.

    Runs one multi-source BFS from the changed set over the reversed graph,
    which yields, for every reachable node, the shortest path *from* the
    nearest changed module; reversing each gives the import path *to* it.
    Ranked shortest-first (ties broken by qualname) and capped.
    """
    sources = {q for q in changed if q in graph}
    if not impacted or not sources:
        return (), 0

    # On the reversed graph, a path source -> ... -> node corresponds to the
    # import path node -> ... -> source in the original (importer -> imported).
    rev_paths = nx.multi_source_dijkstra_path(graph.reverse(copy=False), sources)

    ranked = sorted(
        (m for m in impacted if m in rev_paths),
        key=lambda m: (len(rev_paths[m]), m),
    )
    selected = ranked if max_chains < 0 else ranked[:max_chains]

    chains: list[CausalChain] = []
    for m in selected:
        forward = tuple(reversed(rev_paths[m]))  # [impacted, ..., changed]
        hops = tuple(
            CausalHop(
                source=u,
                target=v,
                lines=_edge_lines(graph, u, v),
                implicit=graph[u][v].get("implicit"),
            )
            for u, v in pairwise(forward)
        )
        chains.append(CausalChain(impacted=m, changed=forward[-1], via=forward, hops=hops))
    return tuple(chains), len(ranked) - len(selected)


def _edge_lines(graph: nx.DiGraph, src: str, dst: str) -> tuple[int, ...]:
    """Import lines for the `src -> dst` edge, falling back to call sites.

    Pure call edges (e.g. `import pkg; pkg.sub.foo()`) carry no import
    `lines` but do carry `call_lines`; surface those so every hop has a
    citation. Implicit package-initialization edges have no source lines.
    """
    data = graph[src][dst]
    lines = data.get("lines") or data.get("call_lines") or ()
    return tuple(sorted(set(lines)))


def _index_by_path(graph: nx.DiGraph) -> dict[Path, list[str]]:
    """The internal modules at each file, links followed.

    More than one when links give a file several modules: two packages whose
    `__init__.py` link to it, or a test file that is a link to it (#1820).
    """
    out: dict[Path, list[str]] = {}
    for qualname, data in graph.nodes(data=True):
        if data.get("external"):
            continue
        raw = data.get("path")
        if raw:
            out.setdefault(Path(raw).resolve(), []).append(qualname)
    return out
