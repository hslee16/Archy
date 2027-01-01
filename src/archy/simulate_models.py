"""What a simulation reports, apart from the engine that computes it.

A module that only renders a `SimulateReport` reads it from here and so does not
depend on the simulation itself.

archy:owns        AppliedDelta, EdgeRef, PropagationDelta, SimulateReport
archy:mirrored-by SimulateReport -> archy.cli_history, archy.cli_render_history,
                  archy.mcp_runs_diff, archy.simulate
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, computed_field

from archy.diff_models import (
    CycleSetDiff,
    DiffSummary,
    ReachViolationSetDiff,
    ScoreDelta,
    SdpViolationSetDiff,
    ViolationSetDiff,
)
from archy.graph_models import UnresolvedHint
from archy.simulate_rewrite import AppliedMove
from archy.simulate_why import UnmovedAxis


class EdgeRef(BaseModel):
    """A directed dependency `source -> target` (source imports target)."""

    model_config = ConfigDict(frozen=True)

    source: str
    target: str


class AppliedDelta(BaseModel):
    """What the simulation actually did, echoed back so nothing is silent."""

    model_config = ConfigDict(frozen=True)

    added_edges: tuple[EdgeRef, ...]
    removed_edges: tuple[EdgeRef, ...]
    unresolved: tuple[str, ...]
    no_op_adds: tuple[EdgeRef, ...]
    no_op_removes: tuple[EdgeRef, ...]
    rejected: tuple[str, ...]
    # Each spec dropped because an endpoint matched no internal module, as
    # `add a -> b` / `remove a -> b`: `unresolved` names the endpoints, this names
    # the edges that were therefore never applied.
    skipped: tuple[str, ...] = ()
    unresolved_hints: tuple[UnresolvedHint, ...] = ()
    # Module moves, each with the places it could not rewrite faithfully (#1550).
    moves: tuple[AppliedMove, ...] = ()

    # `computed_field`, not a bare property: FastMCP sends `model_dump()`, which
    # drops a plain property, so the verdict would reach the CLI and not the agent.
    @computed_field
    @property
    def coverage(self) -> Literal["complete", "partial", "none"]:
        """Whether every requested edge and move was simulated.

        `none` means the deltas in the report describe an unchanged graph, so a
        `+0.000` there is not a prediction that the edit is free. An edge that
        already exists, or one absent from a remove, still counts as simulated:
        those are answers, listed under `no_op_adds` / `no_op_removes`.
        """
        unrewritten = any(move.unresolved for move in self.moves)
        if not any((self.skipped, self.rejected, unrewritten)):
            return "complete"
        answered = (
            self.added_edges,
            self.removed_edges,
            self.no_op_adds,
            self.no_op_removes,
            self.moves,
        )
        return "partial" if any(answered) else "none"

    def nothing_simulated_headline(self) -> str:
        """The headline for `coverage == "none"`, shared by every surface (#795)."""
        why = (
            "every edge spec was rejected"
            if self.rejected and not self.skipped
            else "no edge resolved"
        )
        return f"nothing simulated: {why}, so no score, cycle or violation delta was computed"


class PropagationDelta(BaseModel):
    """Blast-radius (MacCormack propagation cost) before vs after the delta."""

    model_config = ConfigDict(frozen=True)

    before: float
    after: float
    delta: float


class SimulateReport(BaseModel):
    """Consequence of a hypothetical edge delta. Mirrors the `archy_diff` shape.

    `score_delta` / `cycles` / `violations` / `sdp_violations` / `summary` are
    the same fields `archy_diff` returns, computed against the hypothetical
    graph. `new_back_edges` names the added edges that close a cycle and
    `propagation_cost` adds the blast-radius view. Nothing here was written to
    disk.
    """

    model_config = ConfigDict(frozen=True)

    applied: AppliedDelta
    score_delta: ScoreDelta
    cycles: CycleSetDiff
    violations: ViolationSetDiff
    sdp_violations: SdpViolationSetDiff
    # False means no SDP check ran, so an empty `sdp_violations` says nothing (#1836).
    sdp_enabled: bool = False
    # "Would removing this import break a required-reach rule?" is one of the
    # few questions simulate can answer that reading the diff cannot: deleting a
    # seemingly-unused bootstrap import is invisible in every other view.
    required_violations: ReachViolationSetDiff = ReachViolationSetDiff()
    new_back_edges: tuple[EdgeRef, ...]
    propagation_cost: PropagationDelta
    # Empty when nothing was simulated: every delta is then 0 for that reason alone.
    unmoved_axes: tuple[UnmovedAxis, ...] = ()
    summary: DiffSummary
    # Files that did not parse cleanly, so their edges may be missing (#1329).
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()
