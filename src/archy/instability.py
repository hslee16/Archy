"""Martin's instability metric (`I`) over an import graph.

For each internal module, `I = Ce / (Ce + Ca)` where:

* Ce (efferent coupling) = number of distinct internal modules this one
  imports. Counts how dependent the module is on others.
* Ca (afferent coupling) = number of distinct internal modules that
  import this one. Counts how depended-on the module is by others.

`I` ranges from 0 (maximally stable: nothing the module depends on can
break it because it depends on nothing) to 1 (maximally unstable: every
change to a dependency could ripple through). External edges are
deliberately excluded so the metric reflects internal architecture, not
how much third-party surface a project pulls in.

Modules with no incoming or outgoing internal edges are reported as
`I = 0.0` (vacuous; no information to compute) rather than left out so
callers can rely on a complete map.

A self-import edge (`u -> u`, from `from . import box as box` inside
`pkg/box.py`) is not a dependency: CPython binds the name to the module
object already in `sys.modules`, so no other module runs. `without_self_imports`
reads those edges out of the graph for every coupling axis that counts
importers, which keeps an unimported module at `I = 0.0` and at fan-in 0.

archy:owns        compute_instability, instability_ratios, without_self_imports
archy:mirrored-by compute_instability -> archy.graph_assemble, archy.mcp_runs_graph,
                  archy.refactor, archy.risk,
                  without_self_imports -> archy.mcp_runs_graph, archy.refactor,
                  archy.risk, archy.score, archy.simulate_why
"""

from __future__ import annotations

from fractions import Fraction

import networkx as nx


def without_self_imports(graph: nx.DiGraph) -> nx.DiGraph:
    """Return a view of `graph` with every self-import edge (`u -> u`) removed.

    `from . import box as box` inside `pkg/box.py` rebinds a name CPython has
    already put in `sys.modules`: no other module executes, so the module
    depends on nothing and nothing depends on it. Counting that loop as one
    afferent *and* one efferent edge made an unimported module read as half
    unstable and as its own importer.

    The loop stays in the graph itself: `cycles` reports a one-module cycle
    for it on purpose (that is a real, if trivial, cycle to close). Views, not
    copies, so narrowing a large graph costs nothing.
    """
    return nx.subgraph_view(graph, filter_edge=lambda u, v: u != v)


def compute_instability(graph: nx.DiGraph) -> dict[str, float]:
    """`instability_ratios` as floats, for display and ranking."""
    return {node: float(ratio) for node, ratio in instability_ratios(graph).items()}


def instability_ratios(graph: nx.DiGraph) -> dict[str, Fraction]:
    """Return Martin's `I` for every internal module in `graph`, exactly.

    Compare these, not the floats, when a threshold decides a verdict.

    Edges to external nodes (`external=True`) are excluded from both Ce
    and Ca counts so the metric is intrinsic to the project's own
    architecture, and self-import edges are read out first so a module
    that only imports itself is not its own dependency.
    """
    graph = without_self_imports(graph)
    internal = {n for n, d in graph.nodes(data=True) if not d.get("external")}
    out: dict[str, Fraction] = {}
    for node in internal:
        ce = sum(1 for succ in graph.successors(node) if succ in internal)
        ca = sum(1 for pred in graph.predecessors(node) if pred in internal)
        total = ce + ca
        out[node] = Fraction(ce, total) if total else Fraction(0)
    return out
