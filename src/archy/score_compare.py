"""`score --compare-to REF`: findings added and resolved since a git ref, then the score (#604).

Nothing here measures anything new. The base is `diff --since`'s
(`diff_since.baseline_at_ref`) and the added and resolved findings are
`diff.compute_diff`'s, so the two commands cannot disagree on which finding is
the same one. This only decides whether the two sides can be compared, names the
score change, and says what the reader should not conclude from it.

A report only: nothing here gates. A base that cannot be compared sets
`not_compared` to the reason, and every comparison field stays empty, so it never
reads as "no change". A ref that is not a commit is refused instead.

archy:owns        AxisScores, Compared, ScoreComparison, Surface, compare_to_ref,
                  score_verdict
archy:mirrored-by ScoreComparison -> archy.cli_render_compare, archy.mcp_payloads,
                  Surface -> archy.cli_history, archy.mcp_runs_check,
                  compare_to_ref -> archy.cli_history, archy.mcp_runs_check
"""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

import networkx as nx
from pydantic import BaseModel, ConfigDict, computed_field

from archy.diff import (
    CapturedSnapshot,
    CycleSetDiff,
    DiffReport,
    ReachViolationSetDiff,
    ScoreDelta,
    SdpViolationSetDiff,
    Snapshot,
    ViolationSetDiff,
    compute_diff,
    take_snapshot,
)
from archy.diff_since import LoadPair, ScanOptions, baseline_at_ref
from archy.gitlog import is_ancestor_of_head, require_commit
from archy.graph import ScanTooLargeError, zero_modules_reason
from archy.graph_namespace import namespace_gap_reason
from archy.layers import LayerConfigError, discover_config, load_config
from archy.score import VACUOUS_SCORE_NOTE, Score
from archy.smell_compare import SmellDiff
from archy.smell_diff import with_smells

# Below this absolute change a score counts as unchanged: it is noise.
NOISE = 0.0005
# A drop of this much or more overall is named a regression. The value of
# `score --strict`'s default tolerance; naming it fails nothing.
TOLERANCE = 0.02

IMPROVED = "improved"
NO_CHANGE = "no change"
SLIGHT_DROP = "slight drop"
REGRESSION = "regression"

NO_CONFIG_NOTE = (
    "No archy.yaml on either side, so layer, stable-dependencies and required-reach "
    "rules were not checked."
)
RULES_CHANGED_NOTE = (
    "archy.yaml differs between the base and the current tree (rules, `exclude:`, `roots:` "
    "or stable-dependencies settings), so added and resolved findings (cycles, smells, "
    "violations) and the score change may all come from the config change and not from "
    "the code."
)
NOT_ANCESTOR_NOTE = (
    "The ref is not an ancestor of HEAD (or a shallow clone lacks the history to tell), so "
    "what changed on the ref's side since the two diverged shows up here too, reversed. "
    "Compare with `git merge-base <ref> HEAD` to see only this branch's changes."
)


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


class Surface(NamedTuple):
    """How the caller scans, and what it called the ref: the CLI's way or MCP's."""

    load_pair: LoadPair
    scan: ScanOptions
    option: str


class Compared(NamedTuple):
    """The comparison, with the current side's snapshot and internal graph."""

    comparison: ScoreComparison
    current: CapturedSnapshot
    graph: nx.DiGraph


class _Base(NamedTuple):
    """What the base's scan saw that its snapshot does not carry."""

    snapshot: Snapshot
    graph_attrs: dict
    sdp: object


def score_verdict(change: float) -> str:
    """What an overall change is called."""
    if change <= -TOLERANCE:
        return REGRESSION
    if change < -NOISE:
        return SLIGHT_DROP
    if change > NOISE:
        return IMPROVED
    return NO_CHANGE


def compare_to_ref(path: Path, ref: str, surface: Surface) -> Compared:
    """`path` now against `path` at `ref`.

    ValueError when `ref` is not a commit or `path` is not in a git repository:
    a mistyped name is refused, not reported.
    """
    require_commit(path, ref, option=surface.option)
    graph, full = surface.load_pair(path)
    current = take_snapshot(graph, config_path=discover_config(path), reach_graph=full)
    assert current.score is not None
    base: _Base | None = None
    if current.score.inputs.module_count == 0:
        problem = zero_modules_reason(path, "scored", graph.graph.get("unreadable_dirs", ()))
    else:
        base, problem = _base_at(path, ref, surface)
    notes: list[str] = []
    if current.score.inputs.module_count == 0:
        notes.append(f"The current score is vacuous: {VACUOUS_SCORE_NOTE}.")
    # What is known of the current side whether or not there is a base to compare with.
    one_sided = ScoreComparison(
        ref=ref,
        not_compared=problem,
        current=_axes(current.score),
        current_modules=current.score.inputs.module_count,
        unparsed_files=tuple(graph.graph.get("unparsed_files", ())),
        unreadable_dirs=tuple(graph.graph.get("unreadable_dirs", ())),
        notes=tuple(notes),
        namespace_warnings=tuple(
            namespace_gap_reason(g) for g in graph.graph.get("namespace_gaps", ())
        ),
    )
    if base is None:
        return Compared(one_sided, current, graph)
    current = with_smells(current, path, surface.scan(path), git_visible=True)
    report = compute_diff(base.snapshot, current)
    notes = [
        *_history_notes(path, ref),
        *_rule_notes(base, current, path),
        *notes,
        *_smell_notes(report),
    ]
    two_sided = {**_two_sided(base, report), "notes": tuple(notes)}
    return Compared(one_sided.model_copy(update=two_sided), current, graph)


def _base_at(path: Path, ref: str, surface: Surface) -> tuple[_Base | None, str | None]:
    """The base, or why there is none to compare with."""
    seen: dict = {}

    def _load(folder: Path) -> tuple:
        seen["folder"] = folder
        graph, full = surface.load_pair(folder)
        seen["attrs"] = dict(graph.graph)
        seen["sdp"] = _sdp_settings(folder)
        return graph, full

    try:
        snapshot = baseline_at_ref(path, ref, _load, surface.scan)
    except (ValueError, LayerConfigError, ScanTooLargeError) as exc:
        reason = str(exc)
        if folder := seen.get("folder"):
            # The temporary checkout is already gone; name files relative to it.
            for spelling in (str(folder.resolve()), str(folder)):
                reason = reason.replace(f"{spelling}/", "")
        return None, f"the project at {ref!r} could not be scanned: {reason}"
    assert snapshot.score is not None
    if snapshot.score.inputs.module_count == 0:
        return None, (
            f"no Python module was found in the project folder at {ref!r} (it may not "
            "have existed there), so the base has no score"
        )
    return _Base(snapshot, seen["attrs"], seen["sdp"]), None


def _two_sided(base: _Base, report: DiffReport) -> dict[str, object]:
    """The fields that exist only when there is a base."""
    before = base.snapshot.score
    delta = report.score_delta
    assert before is not None and delta is not None
    return {
        "cycles": report.cycles,
        "violations": report.violations,
        "sdp_violations": report.sdp_violations,
        "required_violations": report.required_violations,
        "smells": report.smells,
        "base": _axes(before),
        "delta": delta,
        "verdict": score_verdict(delta.overall),
        "base_modules": before.inputs.module_count,
        "base_unparsed_files": tuple(base.graph_attrs.get("unparsed_files", ())),
        "base_unreadable_dirs": tuple(base.graph_attrs.get("unreadable_dirs", ())),
    }


def _smell_notes(report: DiffReport) -> list[str]:
    if report.smells is None:
        return []
    skipped = len(report.smells.skipped)
    unmeasured = (
        f"{skipped} file(s) could not be measured for smells on at least one side, so "
        "their smells are not compared."
    )
    return [*([unmeasured] if skipped else []), *report.smells.notes]


def _history_notes(path: Path, ref: str) -> list[str]:
    return [] if is_ancestor_of_head(path, ref) else [NOT_ANCESTOR_NOTE]


def _sdp_settings(folder: Path) -> object:
    """The stable-dependencies settings, which the rules fingerprint leaves out."""
    config = discover_config(folder)
    return None if config is None else load_config(config).sdp


def _rule_notes(base: _Base, current: CapturedSnapshot, path: Path) -> list[str]:
    sdp = _sdp_settings(path)
    if base.snapshot.rules is None and current.rules is None:
        return [NO_CONFIG_NOTE]
    if base.snapshot.rules != current.rules or base.sdp != sdp:
        return [RULES_CHANGED_NOTE]
    return []


def _axes(score: Score) -> AxisScores:
    return AxisScores(
        overall=score.overall,
        modularity=score.modularity,
        acyclicity=score.acyclicity,
        depth=score.depth,
        equality=score.equality,
        complexity=score.complexity,
    )
