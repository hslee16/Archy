"""Result types for what changed between two snapshots, and the types of the scans behind them.

They live apart from `archy.diff` so that a module needing only the shapes does
not import the scan and comparison behind them.

archy:owns        CycleSetDiff, DiffSummary, DiffSummaryItem, ReachViolationSetDiff,
                  ScoreDelta, SdpViolationSetDiff, ViolationSetDiff, depth_moved,
                  removed_of
archy:mirrored-by DiffSummary -> archy.cli_render_common, archy.diff,
                  archy.diff_summary, archy.simulate, archy.simulate_models,
                  ReachViolationSetDiff -> archy.diff, archy.diff_sets,
                  archy.diff_summary, archy.score_compare_models,
                  archy.simulate_models, ScoreDelta -> archy.cli_render_common,
                  archy.diff, archy.diff_summary, archy.score_compare_models,
                  archy.simulate_models, SdpViolationSetDiff -> archy.diff,
                  archy.diff_sets, archy.diff_summary, archy.score_compare_models,
                  archy.simulate_models, ViolationSetDiff -> archy.diff,
                  archy.diff_sets, archy.diff_summary, archy.score_compare_models,
                  archy.simulate_models, depth_moved -> archy.cli_history,
                  archy.mcp_runs_diff, removed_of -> archy.cli_render_compare,
                  archy.cli_render_history, archy.diff_summary
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, computed_field

from archy.cycles import SHOWN_MODULES, Cycle, shortened
from archy.layers_models import ReachViolation, SdpViolation, Violation

# `(project folder) -> (internal-only graph, full graph)`, the CLI's and MCP's own scan.
LoadPair = Callable[[Path], tuple]


# `(project folder) -> archy.yaml's scan options`, so smells cover the same files.
ScanOptions = Callable[[Path], dict]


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
    # Cycles on both sides, as `current` has them, that gained or lost a path of
    # import-time edges (#1919). Report only. A baseline that did not record it
    # lists neither.
    became_import_time: tuple[Cycle, ...] = ()
    became_deferred: tuple[Cycle, ...] = ()
    # Members of the `resolved` cycles that the baseline scanned and the current
    # scan does not (deleted, renamed, moved or newly excluded). Losing a module
    # also makes its cycle read as resolved; this says which did (#1264). Empty
    # when the baseline recorded no module list, and always for `simulate`.
    removed_modules: tuple[str, ...] = ()

    def shortened(self) -> CycleSetDiff:
        """This diff with each cycle row cut as `cycles.shortened` cuts it (#1969)."""
        rows = ("added", "resolved", "grown", "became_import_time", "became_deferred")
        cut = {name: tuple(map(shortened, getattr(self, name))) for name in rows}
        return self.model_copy(update=cut)


class ViolationSetDiff(BaseModel):
    model_config = ConfigDict(frozen=True)

    added: tuple[Violation, ...] = ()
    resolved: tuple[Violation, ...] = ()
    # Sources and targets of the `resolved` violations that the baseline scanned
    # and the current scan does not (#1264), as `CycleSetDiff.removed_modules`.
    removed_modules: tuple[str, ...] = ()


def removed_of(modules: Iterable[str], removed: Iterable[str]) -> tuple[str, ...]:
    """Which of a resolved finding's `modules` are among the `removed` ones."""
    gone = set(removed)
    return tuple(m for m in modules if m in gone)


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
    # `len(modules)` before `shortened` cut it.
    uncut: int | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def modules_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut - len(self.modules)

    def shortened(self) -> DiffSummaryItem:
        return self.model_copy(
            update={"modules": self.modules[:SHOWN_MODULES], "uncut": len(self.modules)}
        )


class DiffSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    headline: str
    top_regressions: tuple[DiffSummaryItem, ...]
    top_improvements: tuple[DiffSummaryItem, ...]

    def shortened(self) -> DiffSummary:
        return self.model_copy(
            update={
                "top_regressions": tuple(i.shortened() for i in self.top_regressions),
                "top_improvements": tuple(i.shortened() for i in self.top_improvements),
            }
        )
