"""The result of `score --compare-to`, apart from the code that computes it.

`archy.mcp_payloads` carries this shape on the wire, and importing it from
`archy.score_compare` would bring in the whole comparison with it.

archy:owns        AxisScores, ScoreComparison, fell, rose, within_noise
archy:mirrored-by ScoreComparison -> archy.cli_render_compare, archy.mcp_payloads,
                  archy.score_compare, fell -> archy.diff_summary, archy.score_compare,
                  rose -> archy.diff, archy.diff_summary, archy.score_compare,
                  within_noise -> archy.cli_render_compare, archy.diff_summary
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, computed_field

from archy.diff_models import (
    CycleSetDiff,
    ReachViolationSetDiff,
    ScoreDelta,
    SdpViolationSetDiff,
    ViolationSetDiff,
)
from archy.score_thresholds import FLOAT_SLACK
from archy.score_thresholds import TOLERANCE as TOLERANCE
from archy.score_thresholds import is_regression as is_regression
from archy.smell_compare import SmellDiff

# Below this absolute change a score counts as unchanged: it is noise.
NOISE = 0.0005


def within_noise(change: float) -> bool:
    return abs(change) <= NOISE + FLOAT_SLACK


def rose(change: float) -> bool:
    return change > 0 and not within_noise(change)


def fell(change: float) -> bool:
    return change < 0 and not within_noise(change)


class AxisScores(BaseModel):
    model_config = ConfigDict(frozen=True)

    overall: float
    modularity: float
    acyclicity: float
    depth: float
    equality: float
    complexity: float


class ScoreComparison(BaseModel):
    """The current tree against the project at `ref`.

    The finding sets and `smells` mean "none" only when `compared` is true.
    """

    model_config = ConfigDict(frozen=True)

    ref: str
    # Why the two sides cannot be compared; None when they were.
    not_compared: str | None = None
    cycles: CycleSetDiff = CycleSetDiff()
    violations: ViolationSetDiff = ViolationSetDiff()
    sdp_violations: SdpViolationSetDiff = SdpViolationSetDiff()
    # False means no SDP check ran, so an empty `sdp_violations` says nothing (#1836).
    sdp_enabled: bool | None = None
    # The same of the ref; None when it does not say.
    baseline_sdp_enabled: bool | None = None
    required_violations: ReachViolationSetDiff = ReachViolationSetDiff()
    smells: SmellDiff | None = None
    current: AxisScores
    base: AxisScores | None = None
    delta: ScoreDelta | None = None
    verdict: str | None = None
    current_modules: int
    base_modules: int | None = None
    noise: float = NOISE
    tolerance: float = TOLERANCE
    # archy's own sentences only: Markdown prints them as they are.
    notes: tuple[str, ...] = ()
    # Each names directories of the project, so Markdown has to quote it.
    namespace_warnings: tuple[str, ...] = ()
    # What each scan could not read; findings from those files are missing.
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()
    base_unparsed_files: tuple[str, ...] = ()
    base_unreadable_dirs: tuple[str, ...] = ()

    # computed_field, not @property: `model_dump()` drops a plain property.
    @computed_field
    @property
    def compared(self) -> bool:
        return self.not_compared is None

    @computed_field
    @property
    def verdict_caveat(self) -> str | None:
        """Why the verdict and the counts may be wrong, to be read beside them."""
        unread = (
            self.unparsed_files
            + self.unreadable_dirs
            + self.base_unparsed_files
            + self.base_unreadable_dirs
        )
        if not self.compared or not unread:
            return None
        return (
            f"{len(unread)} unread path(s) across the two sides: a finding may read as "
            "resolved or added, and the score as better or worse, only because a file "
            "was not read"
        )

    @computed_field
    @property
    def findings_added(self) -> int | None:
        return self._count("added", self.smells.gained if self.smells else ())

    @computed_field
    @property
    def findings_resolved(self) -> int | None:
        return self._count("resolved", self.smells.cleared if self.smells else ())

    def _count(self, side: str, smells: tuple) -> int | None:
        """How many findings were `added` or `resolved`; None when nothing was compared."""
        if not self.compared:
            return None
        sets = (self.cycles, self.violations, self.sdp_violations, self.required_violations)
        return sum(len(getattr(found, side)) for found in sets) + len(smells)
