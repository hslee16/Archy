"""Risk-weighted ranking of `archy diff` deltas for the agent loop.

`compute_diff` returns the raw added/resolved sets plus per-component score
deltas. That's exhaustive but not actionable: an agent has to scan the lists
and re-rank them to decide what to look at first. `summarize_diff` does that
ranking once, using the current graph's `compute_edit_risk` map to weight
each delta by how central and fragile the involved modules are.

Item kinds:

* ``cycle_added`` / ``cycle_resolved`` - risk = max edit_risk over cycle members
* ``violation_added`` / ``violation_resolved`` - risk = max(source, target)
* ``sdp_violation_added`` / ``sdp_violation_resolved`` - same as violation
* ``required_reach_violation_added`` / ``..._resolved`` - risk = the offending
  module's edit_risk (0.0 for a whole-rule item, which names no module)
* ``score_component_drop`` / ``score_component_gain`` - risk = clamp(|delta| * 5, 0, 1);
  listed only when |delta| is above `score_compare_models.NOISE`, so a change
  that prints as 0.000 is not one (#1717)

Score-component items use magnitude rather than module risk because they're
project-wide signals with no module to weight against. The x5 scaler maps
a 0.20 drop to risk 1.0, which matches the empirical "big regression" floor
on the 27-project bench.

Each item also carries a `prompt`: the same delta reframed as the judgment
question a reviewer should answer ("new cycle a -> b; intended, or should an
edge be inverted?"). A number tells you *what changed*; the question tells
you *what to decide*. This is the lightweight human-facing layer the review
brief consumes.

archy:owns        summarize_diff
archy:mirrored-by summarize_diff -> archy.cli_history, archy.mcp_runs_diff,
                  archy.simulate
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple, Protocol

import networkx as nx

from archy.cycles import Cycle
from archy.diff_models import (
    CycleSetDiff,
    DiffSummary,
    DiffSummaryItem,
    ReachViolationSetDiff,
    ScoreDelta,
    SdpViolationSetDiff,
    ViolationSetDiff,
    removed_of,
)
from archy.layers_models import ReachViolation, SdpViolation, Violation
from archy.risk import compute_edit_risk
from archy.score_compare_models import fell, rose, within_noise
from archy.smell_compare import SmellDiff

_COMPONENT_NAMES = ("modularity", "acyclicity", "depth", "equality", "complexity")
_SCORE_MAGNITUDE_SCALER = 5.0
# Cycles in giant SCCs (e.g., dagster's 200+ module cycle) would dump every
# member into a single description line, making the text output unreadable.
# Truncate to a handful of members and append a "(+N more)" suffix; full
# member lists remain in `modules`.
_MAX_CYCLE_MEMBERS_IN_DESCRIPTION = 5


class _Findings(Protocol):
    """What a summary reads from a `DiffReport`.

    Declared here so that summarizing does not import `archy.diff` and the scan
    and comparison behind it. Read-only properties, since the report is frozen.
    """

    @property
    def score_delta(self) -> ScoreDelta | None: ...
    @property
    def added_imports_note(self) -> str | None: ...
    @property
    def baseline_empty(self) -> bool: ...
    @property
    def cycles(self) -> CycleSetDiff: ...
    @property
    def violations(self) -> ViolationSetDiff: ...
    @property
    def sdp_violations(self) -> SdpViolationSetDiff: ...
    @property
    def required_violations(self) -> ReachViolationSetDiff: ...
    @property
    def smells(self) -> SmellDiff | None: ...


def summarize_diff(
    diff: _Findings, graph: nx.DiGraph, *, top_n: int = 5, hypothetical: bool = False
) -> DiffSummary:
    """Rank diff items by risk and produce a structured headline.

    `graph` is the current (post-edit) graph; risk is computed once over it.
    Items are sorted by risk descending, ties broken by description for
    determinism. When `hypothetical` is set (the `archy_simulate` path, where the
    delta has not been written), each item's `prompt` is phrased in conditional
    mood ("would form a cycle… Proceed?") instead of indicative past tense
    ("formed a cycle… Intended?").
    """
    risk = compute_edit_risk(graph)
    regressions = _collect_regressions(diff, risk, hypothetical)
    improvements = _collect_improvements(diff, risk, hypothetical)
    return DiffSummary(
        headline=_make_headline(diff),
        top_regressions=_rank(regressions, top_n),
        top_improvements=_rank(improvements, top_n),
    )


# Prompt wording. Indicative (a real diff, the edit happened) vs conditional
# (a simulation, the edit has not happened). Kept side by side so the two moods
# stay in sync as the vocabulary evolves.


def _cycle_added_prompt(members: str, hypothetical: bool, scored: bool) -> str:
    if hypothetical:
        return (
            f"Acyclicity would drop because {members} would form an import cycle. "
            "Proceed, or pick a different seam?"
        )
    # With no score delta there is no drop to speak of (#1240).
    lead = "Acyclicity dropped because " if scored else ""
    return (
        f"{lead}{members} now form an import cycle. "
        "Intended, or should an edge be inverted or removed to break it?"
    )


def _violation_added_prompt(source: str, target: str, boundary: str, hypothetical: bool) -> str:
    if hypothetical:
        return (
            f"{source} -> {target} would cross the forbidden {boundary} boundary. "
            "Proceed, or route through an allowed seam?"
        )
    return (
        f"{source} -> {target} now crosses the forbidden {boundary} boundary. "
        "Intended, or a leak to route through an allowed seam?"
    )


def _sdp_added_prompt(v: SdpViolation, hypothetical: bool) -> str:
    tail = f"(I={v.source_instability:.2f} -> {v.target_instability:.2f})"
    if hypothetical:
        return (
            f"{v.source} would depend on the less-stable {v.target} {tail}. "
            "Proceed, or keep the dependency in the stable direction?"
        )
    return (
        f"{v.source} now depends on the less-stable {v.target} {tail}. "
        "Intended, or should the dependency follow stability?"
    )


def _reach_added_prompt(module: str, must_reach: str, reason: str, hypothetical: bool) -> str:
    """The one prompt that must carry the config author's `reason`.

    The others describe a structure the reviewer can see for themselves. This
    one reports an ABSENCE: the module stopped reaching something, and nothing
    in the diff shows why that mattered. Without the reason, the cheapest way to
    make the question go away is to delete the rule.
    """
    why = f" ({reason})" if reason else ""
    if hypothetical:
        return (
            f"{module} would stop reaching {must_reach}{why}. "
            "Proceed, or keep the import path that satisfies the rule?"
        )
    return (
        f"{module} no longer reaches {must_reach}{why}. "
        "Intended, or was a bootstrap import removed as unused?"
    )


def _reach_resolved_prompt(module: str, must_reach: str, rule: str, hypothetical: bool) -> str:
    # Simulate keeps the config and the modules and changes only edges, so there
    # the cause is the added import. A real diff resolves the row for other
    # reasons too (for example a removed or edited rule, or a deleted module), and
    # the row does not say which, so the prompt asks. It names the old rule
    # because an edited rule can report the same module again as an added row.
    if hypothetical:
        return f"{module} would reach {must_reach}. Confirm that is the intended bootstrap path."
    return (
        f"The rule `{rule}` no longer reports {module}. Which change resolved it: "
        "an import, or a change to the rule or the module? "
        "If the rule changed, read its current violations."
    )


def _reach_modules(module: str | None) -> tuple[str, ...]:
    """A reach violation names one module, or none when the whole rule is dead."""
    return (module,) if module else ()


def _score_drop_prompt(name: str, delta: float, hypothetical: bool) -> str:
    if hypothetical:
        return f"{name} would drop {delta:+.3f}. Acceptable, or pick a different approach?"
    return (
        f"{name} dropped {delta:+.3f}. Acceptable for this change, "
        "or a regression to address before committing?"
    )


def _removed_note(removed: tuple[str, ...]) -> str:
    """How a resolved finding names the modules of its that the scan no longer holds."""
    noun, verb = ("module", "is") if len(removed) == 1 else ("modules", "are")
    return f"{noun} {_format_modules(removed)} {verb} no longer scanned"


def _described(description: str, removed: tuple[str, ...]) -> str:
    """`description`, and after it which of the finding's modules are no longer scanned."""
    return f"{description}; {_removed_note(removed)}" if removed else description


def _with_removed(prompt: str, removed: tuple[str, ...]) -> str:
    """`prompt`, and after it the question a deletion raises: a finding also clears
    when its code is deleted. A rename and a new `exclude:` end here too, so it asks."""
    if not removed:
        return prompt
    return (
        f"{prompt} The {_removed_note(removed)}. "
        "If that was a deletion, confirm what the code did was meant to go."
    )


def _cycle_resolved_prompt(members: str, hypothetical: bool) -> str:
    if hypothetical:
        return f"Cycle {members} would be resolved. Confirm that is the intended decoupling."
    return f"Cycle {members} is gone. Confirm this was the intended decoupling."


def _violation_resolved_prompt(source: str, target: str, boundary: str, hypothetical: bool) -> str:
    if hypothetical:
        return f"{source} -> {target} would no longer cross {boundary}. Confirm that is intended."
    return (
        f"{source} -> {target} no longer crosses {boundary}. "
        "Confirm the dependency was meant to be removed."
    )


def _sdp_resolved_prompt(source: str, target: str, hypothetical: bool) -> str:
    verb = "would no longer" if hypothetical else "no longer"
    return (
        f"{source} -> {target} {verb} violate the Stable Dependencies Principle. "
        "Confirm this is intended."
    )


# Depth is the longest path through the graph with each cycle collapsed to one
# node, so a new cycle can shorten it and even raise the overall score (#1057).
_CYCLE_DEPTH_NOTE = "a new cycle can raise depth by collapsing its modules, so not a real gain"


def _may_be_the_new_cycle(diff: _Findings) -> bool:
    score = diff.score_delta
    return bool(diff.cycles.added) and score is not None and rose(score.depth)


def _score_gain_item(
    name: str, delta: float, diff: _Findings, hypothetical: bool
) -> DiffSummaryItem:
    description = f"{name} improved {delta:+.3f}"
    prompt = _score_gain_prompt(name, delta, hypothetical)
    if name == "depth" and _may_be_the_new_cycle(diff):
        verb = "would rise" if hypothetical else "rose"
        description = f"depth rose {delta:+.3f}: {_CYCLE_DEPTH_NOTE}"
        prompt = f"depth {verb} {delta:+.3f}, but {_CYCLE_DEPTH_NOTE}. Look at the new cycle."
    return DiffSummaryItem(
        kind="score_component_gain",
        risk=_score_risk(delta),
        modules=(),
        description=description,
        prompt=prompt,
    )


def _score_gain_prompt(name: str, delta: float, hypothetical: bool) -> str:
    verb = "would improve" if hypothetical else "improved"
    return f"{name} {verb} {delta:+.3f}. No action needed; noted for context."


def _component_deltas(diff: _Findings) -> list[tuple[str, float]]:
    # A findings-only baseline records no score, so there are no deltas.
    if diff.score_delta is None:
        return []
    return [(name, getattr(diff.score_delta, name)) for name in _COMPONENT_NAMES]


class _Finding(NamedTuple):
    """A delta that names modules, before the graph has weighted it."""

    kind: str
    modules: tuple[str, ...]
    description: str
    prompt: str


def _weighted(findings: Iterable[_Finding], risk: dict[str, float]) -> list[DiffSummaryItem]:
    return [
        DiffSummaryItem(risk=_max_module_risk(f.modules, risk), **f._asdict()) for f in findings
    ]


def _cycle_added(cycle: Cycle, hypothetical: bool, scored: bool) -> _Finding:
    members = _format_modules(cycle.modules)
    prompt = _cycle_added_prompt(members, hypothetical, scored)
    return _Finding("cycle_added", tuple(cycle.modules), f"new cycle: {members}", prompt)


def _violation_added(v: Violation, hypothetical: bool) -> _Finding:
    boundary = f"{v.rule.from_layer} -> {v.rule.to_layer}"
    return _Finding(
        kind="violation_added",
        modules=(v.source, v.target),
        description=f"new layer violation: {v.source} -> {v.target} ({boundary})"
        + v.type_only_note(),
        prompt=_violation_added_prompt(v.source, v.target, boundary, hypothetical)
        + (f" The rule's reason: {v.rule.reason}" if v.rule.reason else ""),
    )


def _sdp_added(v: SdpViolation, hypothetical: bool) -> _Finding:
    return _Finding(
        kind="sdp_violation_added",
        modules=(v.source, v.target),
        description=(
            f"new SDP violation: {v.source} (I={v.source_instability:.2f}) -> "
            f"{v.target} (I={v.target_instability:.2f})"
        ),
        prompt=_sdp_added_prompt(v, hypothetical),
    )


def _reach_added(v: ReachViolation, hypothetical: bool) -> _Finding:
    if v.module is None:
        # The whole rule went dead (a pattern matches nothing, or the
        # entrypoints could not be derived). Nothing "stopped reaching"
        # anything, so the import-removal question would send the reader
        # after the wrong cause; the detail names the real one.
        rule = f"{v.rule.describe_source()} must reach {v.rule.must_reach}"
        description = f"required-reach rule can no longer be checked ({rule}): {v.detail}"
        prompt = f"The rule `{rule}` is not being evaluated. Fix what the detail names first."
    else:
        description = (
            f"new required-reach violation: {v.module} no longer reaches {v.rule.must_reach}"
        )
        prompt = _reach_added_prompt(v.module, v.rule.must_reach, v.rule.reason, hypothetical)
    return _Finding("required_reach_violation_added", _reach_modules(v.module), description, prompt)


def _score_drop_item(name: str, delta: float, hypothetical: bool) -> DiffSummaryItem:
    return DiffSummaryItem(
        kind="score_component_drop",
        risk=_score_risk(delta),
        modules=(),
        description=f"{name} dropped {delta:+.3f}",
        prompt=_score_drop_prompt(name, delta, hypothetical),
    )


def _collect_regressions(
    diff: _Findings, risk: dict[str, float], hypothetical: bool
) -> list[DiffSummaryItem]:
    findings = [
        *(_cycle_added(c, hypothetical, diff.score_delta is not None) for c in diff.cycles.added),
        *(_violation_added(v, hypothetical) for v in diff.violations.added),
        *(_sdp_added(v, hypothetical) for v in diff.sdp_violations.added),
        *(_reach_added(v, hypothetical) for v in diff.required_violations.added),
    ]
    drops = [
        _score_drop_item(name, delta, hypothetical)
        for name, delta in _component_deltas(diff)
        if fell(delta)
    ]
    return _weighted(findings, risk) + drops


def _cycle_resolved(cycle: Cycle, hypothetical: bool, removed: tuple[str, ...]) -> _Finding:
    members = _format_modules(cycle.modules)
    gone = removed_of(cycle.modules, removed)
    description = _described(f"cycle resolved: {members}", gone)
    prompt = _with_removed(_cycle_resolved_prompt(members, hypothetical), gone)
    return _Finding("cycle_resolved", tuple(cycle.modules), description, prompt)


def _violation_resolved(v: Violation, hypothetical: bool, removed: tuple[str, ...]) -> _Finding:
    boundary = f"{v.rule.from_layer} -> {v.rule.to_layer}"
    description = f"layer violation resolved: {v.source} -> {v.target} ({boundary})"
    gone = removed_of((v.source, v.target), removed)
    return _Finding(
        kind="violation_resolved",
        modules=(v.source, v.target),
        description=_described(description, gone),
        prompt=_with_removed(
            _violation_resolved_prompt(v.source, v.target, boundary, hypothetical), gone
        ),
    )


def _sdp_resolved(v: SdpViolation, hypothetical: bool) -> _Finding:
    return _Finding(
        kind="sdp_violation_resolved",
        modules=(v.source, v.target),
        description=f"SDP violation resolved: {v.source} -> {v.target}",
        prompt=_sdp_resolved_prompt(v.source, v.target, hypothetical),
    )


def _reach_resolved(v: ReachViolation, hypothetical: bool) -> _Finding:
    if v.module is None:
        rule = f"{v.rule.describe_source()} must reach {v.rule.must_reach}"
        # The rule could not fire at the base. It may fire now, or it may be gone.
        description = f"required-reach report that the rule could not fire is gone ({rule})"
        prompt = (
            f"The report that `{rule}` could not fire is gone. "
            "If the rule is still configured, read its current violations."
        )
    else:
        rule = f"{v.rule.describe_source()} must reach {v.rule.must_reach}"
        description = f"required-reach violation no longer reported: {v.module} (rule: {rule})"
        prompt = _reach_resolved_prompt(v.module, v.rule.must_reach, rule, hypothetical)
    return _Finding(
        "required_reach_violation_resolved", _reach_modules(v.module), description, prompt
    )


def _collect_improvements(
    diff: _Findings, risk: dict[str, float], hypothetical: bool
) -> list[DiffSummaryItem]:
    findings = [
        *(
            _cycle_resolved(c, hypothetical, diff.cycles.removed_modules)
            for c in diff.cycles.resolved
        ),
        *(
            _violation_resolved(v, hypothetical, diff.violations.removed_modules)
            for v in diff.violations.resolved
        ),
        *(_sdp_resolved(v, hypothetical) for v in diff.sdp_violations.resolved),
        *(_reach_resolved(v, hypothetical) for v in diff.required_violations.resolved),
    ]
    # Keep resolved findings even when a score rise cannot count as an improvement.
    if diff.added_imports_note:
        return _weighted(findings, risk)
    gains = [
        _score_gain_item(name, delta, diff, hypothetical)
        for name, delta in _component_deltas(diff)
        if rose(delta)
    ]
    return _weighted(findings, risk) + gains


def _format_modules(modules: tuple[str, ...] | list[str]) -> str:
    members = list(modules)
    if len(members) <= _MAX_CYCLE_MEMBERS_IN_DESCRIPTION:
        return ", ".join(members)
    shown = members[:_MAX_CYCLE_MEMBERS_IN_DESCRIPTION]
    remaining = len(members) - _MAX_CYCLE_MEMBERS_IN_DESCRIPTION
    return f"{', '.join(shown)} (+{remaining} more)"


def _max_module_risk(modules: tuple[str, ...] | list[str], risk: dict[str, float]) -> float:
    values = [risk.get(m, 0.0) for m in modules]
    return max(values) if values else 0.0


def _score_risk(delta: float) -> float:
    magnitude = abs(delta) * _SCORE_MAGNITUDE_SCALER
    if magnitude > 1.0:
        return 1.0
    return magnitude


def _rank(items: list[DiffSummaryItem], top_n: int) -> tuple[DiffSummaryItem, ...]:
    items.sort(key=lambda i: (-round(i.risk, 2), i.description))
    return tuple(items[:top_n])


def _overall_part(diff: _Findings) -> str:
    # No delta to state: the baseline scanned no module, or records no score.
    if diff.baseline_empty:
        return "baseline has no Python module"
    score = diff.score_delta
    if score is None:
        return "score not in baseline"
    # An agent investigates `overall -...`, so noise must not print as -0.000 (#1731).
    overall = 0.0 if within_noise(score.overall) else score.overall
    return f"overall {overall:+.3f}"


def _driver_parts(diff: _Findings) -> list[str]:
    ranked = sorted(_component_deltas(diff), key=lambda item: abs(item[1]), reverse=True)
    drivers = [f"{name} {delta:+.2f}" for name, delta in ranked if abs(delta) >= 0.01]
    return ["driven by " + ", ".join(drivers[:3])] if drivers else []


def _count_parts(diff: _Findings) -> list[str]:
    sets = (
        ("cycles", diff.cycles),
        ("violations", diff.violations),
        ("sdp", diff.sdp_violations),
        ("required-reach", diff.required_violations),
    )
    return [
        f"{label} +{len(changed.added)}/-{len(changed.resolved)}"
        for label, changed in sets
        if changed.added or changed.resolved
    ]


def _make_headline(diff: _Findings) -> str:
    parts = [
        _overall_part(diff),
        *_driver_parts(diff),
        *_count_parts(diff),
        *_smell_parts(diff.smells),
    ]
    return "; ".join([*parts, *_headline_notes(diff)])


def _smell_parts(smells: SmellDiff | None) -> list[str]:
    if smells is None:
        return []
    if not smells.compared:
        return ["smells not compared"]
    parts = []
    if smells.gained or smells.cleared:
        parts.append(f"smells +{len(smells.gained)}/-{len(smells.cleared)}")
    # A change that only adds `# archy: disable=` comments gains and clears
    # nothing, and the headline must not read as if it did nothing (#873).
    if smells.newly_suppressed:
        parts.append(f"smells newly suppressed {len(smells.newly_suppressed)}")
    if smells.newly_unsuppressed:
        parts.append(f"smells no longer suppressed {len(smells.newly_unsuppressed)}")
    if smells.worsened:
        parts.append(f"smells worsened {len(smells.worsened)}")
    return parts


def _headline_notes(diff: _Findings) -> list[str]:
    notes = [f"depth: {_CYCLE_DEPTH_NOTE}"] if _may_be_the_new_cycle(diff) else []
    if diff.added_imports_note:
        notes.append(diff.added_imports_note)
    return notes
