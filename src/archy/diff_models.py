"""Result types for what changed between two snapshots.

They live apart from `archy.diff` so that a module needing only the shapes does
not import the scan and comparison behind them.

archy:owns        CycleSetDiff, ReachViolationSetDiff, ScoreDelta, SdpViolationSetDiff,
                  ViolationSetDiff, depth_moved
archy:mirrored-by CycleSetDiff -> archy.diff, archy.score_compare_models,
                  archy.simulate, ReachViolationSetDiff -> archy.diff,
                  archy.score_compare_models, archy.simulate,
                  ScoreDelta -> archy.cli_render_common, archy.diff,
                  archy.score_compare_models, archy.simulate,
                  SdpViolationSetDiff -> archy.diff, archy.score_compare_models,
                  archy.simulate, ViolationSetDiff -> archy.diff,
                  archy.score_compare_models, archy.simulate,
                  depth_moved -> archy.cli_history, archy.mcp_runs_diff
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from archy.cycles import Cycle
from archy.layers_models import ReachViolation, SdpViolation, Violation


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
