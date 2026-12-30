"""Result types for what changed between two snapshots, and the types of the scans behind them.

They live apart from `archy.diff` so that a module needing only the shapes does
not import the scan and comparison behind them.

archy:owns        CycleSetDiff, DiffSummary, DiffSummaryItem, ReachViolationSetDiff,
                  ScoreDelta, SdpViolationSetDiff, SnapshotEdges, ViolationSetDiff,
                  depth_moved
archy:mirrored-by CycleSetDiff -> archy.diff, archy.diff_summary,
                  archy.score_compare_models, archy.simulate_models,
                  DiffSummary -> archy.cli_render_common, archy.diff,
                  archy.diff_summary, archy.simulate, archy.simulate_models,
                  ReachViolationSetDiff -> archy.diff, archy.diff_summary,
                  archy.score_compare_models, archy.simulate_models,
                  ScoreDelta -> archy.cli_render_common, archy.diff,
                  archy.diff_summary, archy.score_compare_models,
                  archy.simulate_models, SdpViolationSetDiff -> archy.diff,
                  archy.diff_summary, archy.score_compare_models,
                  archy.simulate_models, ViolationSetDiff -> archy.diff,
                  archy.diff_summary, archy.score_compare_models,
                  archy.simulate_models, depth_moved -> archy.cli_history,
                  archy.mcp_runs_diff
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from archy.cycles import Cycle
from archy.layers_models import ReachViolation, SdpViolation, Violation

# `(project folder) -> (internal-only graph, full graph)`, the CLI's and MCP's own scan.
LoadPair = Callable[[Path], tuple]


# `(project folder) -> archy.yaml's scan options`, so smells cover the same files.
ScanOptions = Callable[[Path], dict]


class SnapshotEdges(BaseModel):
    """Directed edges in the scored graph, keyed by positions in Snapshot.modules.

    The sorted module list must match before comparing keys. Recording source:target
    (and :count for calls) keeps full snapshots from repeating long module names.
    """

    model_config = ConfigDict(frozen=True)

    imports: frozenset[str]
    calls: frozenset[str]

    @classmethod
    def of(cls, graph, modules: tuple[str, ...]) -> SnapshotEdges:
        index = {name: i for i, name in enumerate(modules)}
        imports = set()
        calls = set()
        for src, dst, data in graph.edges(data=True):
            if src not in index or dst not in index:
                continue
            edge = f"{index[src]}:{index[dst]}"
            # A call can share an import edge or reach a deeper module on its own.
            kinds = data.get("kinds") or ("import",)
            if "import" in kinds:
                imports.add(edge)
            if "call" in kinds:
                calls.add(f"{edge}:{data.get('call_count', 1)}")
        return cls(imports=frozenset(imports), calls=frozenset(calls))


class ScoreDelta(BaseModel):
    model_config = ConfigDict(frozen=True)

    overall: float
    modularity: float
    acyclicity: float
    depth: float
    equality: float
    complexity: float


def depth_moved(delta: ScoreDelta | None) -> bool:
    """Whether the depth axis changed; False where there is no score to compare."""
    return delta is not None and delta.depth != 0


class CycleSetDiff(BaseModel):
    model_config = ConfigDict(frozen=True)

    added: tuple[Cycle, ...] = ()
    resolved: tuple[Cycle, ...] = ()
    # Baseline cycles whose modules all sit in a larger `added` cycle. They got
    # worse, so they are not `resolved` (#1560).
    grown: tuple[Cycle, ...] = ()


class ViolationSetDiff(BaseModel):
    model_config = ConfigDict(frozen=True)

    added: tuple[Violation, ...] = ()
    resolved: tuple[Violation, ...] = ()


class SdpViolationSetDiff(BaseModel):
    model_config = ConfigDict(frozen=True)

    added: tuple[SdpViolation, ...] = ()
    resolved: tuple[SdpViolation, ...] = ()


class ReachViolationSetDiff(BaseModel):
    """Required-reach failures that appeared or were fixed since the baseline.

    This is the ratchet the feature is actually for. Nothing static derives
    "these entrypoints need the model registry" on its own; once a human writes
    the rule, this is what stops the next edit from quietly undoing it. An
    `added` entry here typically means a bootstrap import was deleted as unused,
    which is exactly what it looks like to a linter and to an agent.
    """

    model_config = ConfigDict(frozen=True)

    added: tuple[ReachViolation, ...] = ()
    resolved: tuple[ReachViolation, ...] = ()


class DiffSummaryItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: str
    risk: float
    modules: tuple[str, ...]
    description: str
    # `description` states the delta ("new cycle: a, b"); `prompt` reframes
    # it as the judgment question a reviewer should answer ("...intended, or
    # should an edge be inverted?"). Numbers don't tell a reviewer what to
    # decide; the question does.
    prompt: str


class DiffSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    headline: str
    top_regressions: tuple[DiffSummaryItem, ...]
    top_improvements: tuple[DiffSummaryItem, ...]
