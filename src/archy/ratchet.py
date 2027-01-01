"""The `archy diff --strict` verdict: no new cycles, no new layer or
required-reach violations, and no weakened rule in archy.yaml.

A ratchet for codebases that already carry findings. `archy cycles --strict`
fails on day one for most existing projects (25 of 28 bench graphs have a
cycle), so the likely response is to delete the gate. This one keeps every
finding the committed baseline already records and fails only on what is new.

**What counts as a new cycle (SCC-subset rule, #521).** A current cycle is
carried when, after ignoring modules the baseline never saw, what remains sits
inside ONE baseline cycle. So shrinking, splitting or renaming within a tangle
passes, a new file joining one passes, and a new import between two modules
already in the same tangle passes. A cycle fails when it forms among modules
that were outside every baseline cycle, when it pulls an existing acyclic
module into a tangle, or when it merges two baseline tangles.

The rejected alternative, keying on edges inside a cycle, would also fail a
new import between two members of one tangle. In a legacy tangle such as
django's 157-module SCC, those imports are routine edits, so that key fires
exactly where the ratchet is meant to stay installed.

"Ignoring modules the baseline never saw" needs the baseline's module list,
which snapshots record since `--strict` shipped. A baseline without one cannot
tell a new file from an existing module, so the verdict is refused rather than
guessed.

**What counts as a new violation.** A forbid-rule violation whose
`(from_layer, to_layer, source, target)` is not in the baseline.

**What counts as a new required-reach violation (#746).** A `required:` row
whose `(source, within, must_reach, module)` is not in the baseline, keyed as
the diff keys it, so a reworded detail is not new. `archy check` fails on the
same row.

**What counts as a weakened rule (#585).** Findings are computed from the
archy.yaml that is on disk now, so deleting `forbid` or excluding the
package that imports across it makes a violation disappear. A findings-only
baseline records a `rules` fingerprint. `strict_verdict` fails when a forbid,
layer, required contract, or root from that fingerprint is gone or weaker,
or when an `exclude` entry was added. A new rule, or a wider layer or
source pattern, does not fail. A git ref with no archy.yaml is compared as
one with no rules, so an `exclude` in the first archy.yaml fails too (#1920).
A baseline written before `rules` existed skips this comparison and says how
to regenerate one. The cycle and violation checks still run.

**What a PASS says it checked (#1186).** See `strict_scope`: the reason names
only the rules that could have fired.

archy:owns        GrownCycle, RulesFingerprint, StrictEdge, StrictFinding,
                  StrictVerdict, apply_rules_fingerprint, evaluate_strict,
                  module_paths_for, refuse_empty_ref, weakened_rules
archy:mirrored-by RulesFingerprint -> archy.diff, archy.diff_since,
                  StrictFinding -> archy.diff, archy.strict_smells,
                  StrictVerdict -> archy.cli_render_github, archy.diff,
                  archy.strict_smells
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, computed_field

from archy.cycles import SHOWN_EDGES, SHOWN_MODULES, Cycle
from archy.layers_models import ENTRYPOINTS_SOURCE, LayerConfig, LayerCoverage, Violation
from archy.layers_open import RECORDED_OPEN
from archy.parse_models import format_names
from archy.strict_scope import checked_findings, coverage_line, layers_not_checked

# A new tangle can carry many edges; the reason lists this many, then a count.
_MAX_EDGES_SHOWN = 10
# One line carries them all, so a large tangle set must not run to thousands of
# characters; the payload lists every one.
_MAX_GROWN_ON_PASS_LINE = 3


class StrictEdge(BaseModel):
    """One import edge a strict finding is about, located for `git blame`."""

    model_config = ConfigDict(frozen=True)

    source: str
    target: str
    # `path:line` for each line the import appears on; just `path` when the
    # line is unknown. Empty when the source module has no file in the graph.
    locations: tuple[str, ...] = ()
    # The names the link takes from `target`, None when unknown (#1720).
    names: tuple[str, ...] | None = None
    # Only `if TYPE_CHECKING:` imports make the edge; set on violations (#1942).
    type_checking_only: bool = False


class StrictFinding(BaseModel):
    """A cycle, violation, required-reach failure, or weakened rule the baseline
    does not allow."""

    model_config = ConfigDict(frozen=True)

    kind: str  # "cycle", "violation", "required", "rule", or "smell"
    modules: tuple[str, ...]
    # For a cycle: its edges that no baseline cycle has (the ones that closed
    # it). For a violation: the forbidden edge itself.
    edges: tuple[StrictEdge, ...]
    detail: str
    # (modules, edges) before `shortened` cut them.
    uncut: tuple[int, int] | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def modules_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[0] - len(self.modules)

    @computed_field
    @property
    def edges_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[1] - len(self.edges)

    def shortened(self) -> StrictFinding:
        return self.model_copy(
            update={
                "modules": self.modules[:SHOWN_MODULES],
                "edges": self.edges[:SHOWN_EDGES],
                "uncut": (len(self.modules), len(self.edges)),
            }
        )


class GrownCycle(BaseModel):
    """A carried cycle that now holds modules the baseline never saw."""

    model_config = ConfigDict(frozen=True)

    modules: tuple[str, ...]
    new_modules: tuple[str, ...]
    # The size of the baseline cycle it is carried under.
    baseline_size: int
    # (modules, new_modules) before `shortened` cut them.
    uncut: tuple[int, int] | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def modules_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[0] - len(self.modules)

    @computed_field
    @property
    def new_modules_omitted(self) -> int:
        return 0 if self.uncut is None else self.uncut[1] - len(self.new_modules)

    def shortened(self) -> GrownCycle:
        """For an answer only."""
        return self.model_copy(
            update={
                "modules": self.modules[:SHOWN_MODULES],
                "new_modules": self.new_modules[:SHOWN_MODULES],
                "uncut": (len(self.modules), len(self.new_modules)),
            }
        )

    @property
    def detail(self) -> str:
        # Counted with what `shortened` left out: `reason` is built at serialization.
        new = len(self.new_modules) + self.new_modules_omitted
        size = len(self.modules) + self.modules_omitted
        # The new modules first: after a rename the two sizes are the same.
        return (
            f"a carried cycle holds {new} module(s) not in the baseline: "
            f"{_shown_or_count(list(self.new_modules), 'modules', total=new)} "
            f"({size} modules; the baseline's had {self.baseline_size})"
        )


class StrictVerdict(BaseModel):
    """The `--strict` result. `passed` and `reason` are computed so every
    surface, MCP's `model_dump()` included, carries them."""

    model_config = ConfigDict(frozen=True)

    baseline: str
    findings: tuple[StrictFinding, ...] = ()
    carried_cycles: int = 0
    carried_violations: int = 0
    # Carried, and so not findings, but not unchanged either: a rename into a
    # tangle or new files joining one pass, and the reader is told (#1907).
    grown_cycles: tuple[GrownCycle, ...] = ()
    # Set when the baseline cannot support a verdict at all. A refused verdict
    # fails: a gate that cannot evaluate must not read as clean.
    refused: str | None = None
    # Set when the baseline predates the rules fingerprint. Not a failure.
    # The cycle and violation ratchet still runs; this only says how to record
    # rules so a later config edit cannot hide a finding.
    rules_hint: str | None = None
    # The coverage `archy check` reports for the current tree. None when no
    # archy.yaml was found, so no layer or required-reach rule ran.
    coverage: LayerCoverage | None = None
    forbid_rules: int = 0
    # Forbid rules whose two layers both hold internal modules, so diff can
    # evaluate them.
    forbid_rules_checkable: int = 0
    required_rules: int = 0
    # Set under `--strict-smells` when the smells could not be compared, so the
    # verdict does not read as "no new smell" for a gate that never looked (#1511).
    smells_unchecked: str | None = None
    # Whether gained smells were made findings, so no report calls them
    # advisory beside a verdict they can fail (#1910).
    smells_gated: bool = False

    @computed_field
    @property
    def passed(self) -> bool:
        return self.refused is None and not self.findings

    @computed_field
    @property
    def layers_not_checked(self) -> str | None:
        return layers_not_checked(self.coverage, self.forbid_rules, self.forbid_rules_checkable)

    @computed_field
    @property
    def reason(self) -> str:
        if self.refused is not None:
            return f"strict diff refused against {self.baseline}: {self.refused}"
        carried = (
            f"{self.carried_cycles} cycle(s) and {self.carried_violations} violation(s) "
            f"carried from {self.baseline}"
        )
        lines = self._finding_lines(carried) if self.findings else [self._pass_line(carried)]
        scope = coverage_line(self.coverage, self.forbid_rules, self.forbid_rules_checkable)
        extra = (scope, *self._pattern_hints(scope), self.rules_hint, self.smells_unchecked)
        return "\n".join([*lines, *(line for line in extra if line)])

    def shortened(self) -> StrictVerdict:
        return self.model_copy(
            update={
                "findings": tuple(f.shortened() for f in self.findings),
                "grown_cycles": tuple(g.shortened() for g in self.grown_cycles),
            }
        )

    def _pattern_hints(self, scope: str | None) -> list[str]:
        """A pattern that matches a package and none of its modules (#1876).

        Indented under the coverage line it explains. Without a `forbid` rule
        there is no such line, and the hints stand on their own: the payload
        carries them either way, and text must not say less than it does.
        """
        if self.coverage is None:
            return []
        indent = "  " if scope else ""
        return [f"{indent}{hint.advice()}" for hint in self.coverage.exact_pattern_hints]

    def _pass_line(self, carried: str) -> str:
        not_checked = self.layers_not_checked
        checked = checked_findings(layers=not_checked is None, required=bool(self.required_rules))
        grown = [cycle.detail for cycle in self.grown_cycles[:_MAX_GROWN_ON_PASS_LINE]]
        if unsaid := len(self.grown_cycles) - len(grown):
            grown.append(f"+{unsaid} more such cycle(s)")
        # "No new cycles" under a report listing one would be read as a
        # contradiction, so say what was carried first.
        none_new = f"no {'other ' if grown else ''}new {checked}"
        return "; ".join(c for c in (*grown, none_new, not_checked, carried) if c)

    def _finding_lines(self, carried: str) -> list[str]:
        lines = [f"{len(self.findings)} new finding(s); {carried}:"]
        lines.extend(f"  {finding.detail}" for finding in self.findings)
        lines.extend(f"  also: {cycle.detail}" for cycle in self.grown_cycles)
        if self.layers_not_checked:
            lines.append(self.layers_not_checked)
        return lines


def refuse_empty_ref(ref: str, regenerate: str) -> StrictVerdict:
    """The refusal for a `--since` ref whose project folder had no module (#1240)."""
    return StrictVerdict(
        baseline=ref,
        refused=(
            f"no Python module in the project folder at {ref!r}, so there is nothing "
            f"to ratchet against. Compare with `{regenerate}`."
        ),
    )


def evaluate_strict(
    *,
    baseline_label: str,
    baseline_modules: tuple[str, ...],
    baseline_cycles: Iterable[Cycle],
    baseline_violations: Iterable[Violation],
    current_cycles: Iterable[Cycle],
    current_violations: Iterable[Violation],
    module_paths: Mapping[str, str],
    ungoverned: tuple[Violation, ...] | None,
    regenerate: str,
) -> StrictVerdict:
    """Compare current findings against a committed baseline.

    `module_paths` maps a module to the file path a reader should see (relative
    to the project when possible), for the `path:line` locations.
    """
    if not baseline_modules:
        return StrictVerdict(
            baseline=baseline_label,
            refused=(
                "the baseline records no module list (written before `--strict` "
                "existed, or from an empty scan), so a new file cannot be told from an "
                f"existing module. Regenerate it with `{regenerate}`."
            ),
        )
    baseline_violations = list(baseline_violations)
    refused = _refusal_for_dead_rules(baseline_violations, ungoverned, regenerate)
    if refused is not None:
        return StrictVerdict(baseline=baseline_label, refused=refused)
    cycle_findings, carried_cycles, grown_cycles = _new_cycles(
        set(baseline_modules), list(baseline_cycles), current_cycles, module_paths
    )
    violation_findings, carried_violations = _new_violations(
        baseline_violations, current_violations, module_paths
    )
    return StrictVerdict(
        baseline=baseline_label,
        findings=(*cycle_findings, *violation_findings),
        carried_cycles=carried_cycles,
        carried_violations=carried_violations,
        grown_cycles=grown_cycles,
    )


def _refusal_for_dead_rules(
    baseline_violations: list[Violation],
    ungoverned: tuple[Violation, ...] | None,
    regenerate: str,
) -> str | None:
    """Why the baseline's violations cannot be judged, or None when they can.

    A baseline violation can only be carried or resolved by a rule that still
    runs. With no archy.yaml, or a layer whose patterns now match nothing (a
    bare `pkg.core` for `pkg.core.**`, a package renamed under the config),
    the violation silently drops out and new ones go unseen: a rule set that
    cannot fire reading as clean.
    """
    if not baseline_violations:
        return None
    remedy = (
        "Restore the rules, or if they were removed on purpose, regenerate the "
        f"baseline with `{regenerate}`."
    )
    if ungoverned is None:
        return (
            f"the baseline records {len(baseline_violations)} layer violation(s), "
            "but no archy.yaml was found for this scan, so no layer rule was "
            f"checked. {remedy}"
        )
    if ungoverned:
        first = ungoverned[0]
        return (
            f"the rules in archy.yaml no longer cover {len(ungoverned)} baseline "
            f"violation(s) whose modules still exist (e.g. {first.source} -> "
            f"{first.target}, {first.rule.from_layer} -> {first.rule.to_layer}), so "
            f"those rules cannot fire. {remedy}"
        )
    return None


class _OldCycles(BaseModel):
    """What the baseline's cycles say about a module or an edge."""

    model_config = ConfigDict(frozen=True)

    cycles: tuple[frozenset[str], ...]
    edges: frozenset[tuple[str, str]]
    # Which baseline cycle each module sat in. An edge between two members of
    # the same one deepened a tangle the baseline already carries; it did not
    # close the new cycle, so naming it would send the reader to the wrong line.
    cycle_of: dict[str, int]

    @classmethod
    def of(cls, baseline_cycles: list[Cycle]) -> _OldCycles:
        cycles = tuple(frozenset(c.modules) for c in baseline_cycles)
        return cls(
            cycles=cycles,
            edges=frozenset((e.source, e.target) for c in baseline_cycles for e in c.edges),
            cycle_of={m: i for i, members in enumerate(cycles) for m in members},
        )

    def closes(self, source: str, target: str) -> bool:
        if (source, target) in self.edges:
            return False
        return self.cycle_of.get(source, -1) != self.cycle_of.get(target, -2)

    def carries(self, cycle: Cycle, seen: set[str]) -> bool:
        if len(cycle.modules) == 1:
            # A self-import is its own kind of cycle: carried only if the
            # baseline had that exact self-edge, not merely because the module
            # once sat in a larger cycle that has since been broken.
            [module] = cycle.modules
            return (module, module) in self.edges
        return bool(seen) and any(seen <= old for old in self.cycles)

    def growth(self, cycle: Cycle, seen: set[str]) -> GrownCycle | None:
        """What a carried cycle took in, or None when it holds nothing new.

        `seen` sits inside one baseline cycle (they never share a module), so
        everything else in `cycle` is a module the baseline never saw.
        """
        new = set(cycle.modules) - seen
        if not new:
            return None
        return GrownCycle(
            modules=tuple(sorted(cycle.modules)),
            new_modules=tuple(sorted(new)),
            baseline_size=next(len(old) for old in self.cycles if seen <= old),
        )


def _new_cycles(
    known: set[str],
    baseline_cycles: list[Cycle],
    current_cycles: Iterable[Cycle],
    module_paths: Mapping[str, str],
) -> tuple[list[StrictFinding], int, tuple[GrownCycle, ...]]:
    """The current cycles the baseline does not carry, how many it does, and
    which of those took in new modules."""
    old = _OldCycles.of(baseline_cycles)
    findings: list[StrictFinding] = []
    grown: list[GrownCycle] = []
    carried_cycles = 0
    for cycle in current_cycles:
        seen = set(cycle.modules) & known
        if old.carries(cycle, seen):
            carried_cycles += 1
            if (growth := old.growth(cycle, seen)) is not None:
                grown.append(growth)
            continue
        findings.append(_cycle_finding(cycle, seen, old, module_paths))
    return findings, carried_cycles, tuple(grown)


def _cycle_finding(
    cycle: Cycle, seen: set[str], old: _OldCycles, module_paths: Mapping[str, str]
) -> StrictFinding:
    closing = [e for e in cycle.edges if old.closes(e.source, e.target)]
    edges = tuple(
        StrictEdge(
            source=e.source,
            target=e.target,
            locations=_locations(module_paths.get(e.source), e.lines),
            names=e.names,
        )
        for e in sorted(closing or cycle.edges, key=lambda e: (e.source, e.target))
    )
    return StrictFinding(
        kind="cycle",
        modules=tuple(sorted(cycle.modules)),
        edges=edges,
        detail=_cycle_detail(cycle, seen, old.cycles, edges),
    )


def _new_violations(
    baseline_violations: list[Violation],
    current_violations: Iterable[Violation],
    module_paths: Mapping[str, str],
) -> tuple[list[StrictFinding], int]:
    """The current violations the baseline does not carry, and how many it does."""
    old_violations = {_violation_key(v) for v in baseline_violations}
    findings: list[StrictFinding] = []
    carried_violations = 0
    for v in current_violations:
        if _violation_key(v) in old_violations:
            carried_violations += 1
            continue
        edge = StrictEdge(
            source=v.source,
            target=v.target,
            locations=_locations(module_paths.get(v.source), v.lines),
            names=v.names,
            type_checking_only=v.type_checking_only,
        )
        findings.append(
            StrictFinding(
                kind="violation",
                modules=(v.source, v.target),
                edges=(edge,),
                detail=(
                    f"new layer violation ({v.rule.from_layer} -> {v.rule.to_layer}): "
                    f"{_edge_text(edge)}{v.type_only_note()}"
                    f"{_reason_text(v.rule.reason)}"
                ),
            )
        )
    return findings, carried_violations


def _reason_text(reason: str) -> str:
    return f"; reason: {reason}" if reason else ""


def _cycle_detail(
    cycle: Cycle,
    seen: set[str],
    old_cycles: tuple[frozenset[str], ...],
    edges: tuple[StrictEdge, ...],
) -> str:
    # A grown legacy tangle has hundreds of members; listing them buries the
    # cause. The finding's `modules` carries the full list either way.
    members = _shown_or_count(sorted(cycle.modules), "modules")
    why = _cycle_why(seen, old_cycles)
    shown = "; ".join(_edge_text(e) for e in edges[:_MAX_EDGES_SHOWN])
    more = f"; +{len(edges) - _MAX_EDGES_SHOWN} more" if len(edges) > _MAX_EDGES_SHOWN else ""
    return f"new import cycle ({why}): {members}. Closing edge(s): {shown}{more}"


def _shown_or_count(names: list[str], noun: str, total: int | None = None) -> str:
    """The names joined, or a count when there are too many to read. `total` is
    how many there are when `names` is only part of them."""
    count = len(names) if total is None else total
    if count <= _MAX_EDGES_SHOWN:
        return ", ".join(names)
    return f"{count} {noun}"


def _cycle_why(seen: set[str], old_cycles: tuple[frozenset[str], ...]) -> str:
    if not seen:
        return "a cycle among modules the baseline never saw"
    if sum(1 for old in old_cycles if seen & old) > 1:
        return "it merges cycles the baseline kept separate"
    outside = sorted(m for m in seen if not any(m in old for old in old_cycles))
    if not outside:
        return "a new cycle"
    return f"it pulls {_shown_or_count(outside, 'acyclic modules')} into a cycle"


def _edge_text(edge: StrictEdge) -> str:
    where = f" at {', '.join(edge.locations)}" if edge.locations else ""
    return f"{edge.source} -> {edge.target}{where}{format_names(edge.names)}"


def _locations(path: str | None, lines: tuple[int, ...]) -> tuple[str, ...]:
    if path is None:
        return ()
    if not lines:
        return (path,)
    return tuple(f"{path}:{line}" for line in lines)


def _violation_key(v: Violation) -> tuple[str, str, str, str]:
    return (v.rule.from_layer, v.rule.to_layer, v.source, v.target)


class RulesFingerprint(BaseModel):
    """Canonical archy.yaml rules a findings-only baseline commits.

    Lists are sorted and de-duplicated so two equivalent configs write the
    same bytes. `required` entries are `(source, must_reach, within)` and
    omit `reason`, which does not change what the rule covers.
    """

    model_config = ConfigDict(frozen=True)

    forbid: tuple[tuple[str, str], ...] = ()
    layers: tuple[tuple[str, tuple[str, ...]], ...] = ()
    required: tuple[tuple[str, str, str | None], ...] = ()
    exclude: tuple[str, ...] = ()
    roots: tuple[str, ...] = ()
    # `forbid_exclude_type_checking_imports`: every forbid rule checks less (#1942).
    type_only_left_out: bool = False

    @classmethod
    def of(cls, config: LayerConfig) -> RulesFingerprint:
        """The canonical rules of a loaded archy.yaml."""
        rules = cls.canonical(
            forbid=((rule.from_layer, rule.to_layer) for rule in config.forbid),
            # An open layer has no patterns to record; this keeps dropping it a weakening.
            layers=(
                (layer.name, RECORDED_OPEN if layer.external else layer.patterns)
                for layer in config.layers
            ),
            required=((rule.source, rule.must_reach, rule.within) for rule in config.required),
            exclude=config.excluded(),
            roots=config.roots,
        )
        on = config.forbid_exclude_type_checking_imports
        return rules.model_copy(update={"type_only_left_out": on})

    @classmethod
    def canonical(
        cls,
        *,
        forbid: Iterable[tuple[str, str]] = (),
        layers: Iterable[tuple[str, Iterable[str]]] = (),
        required: Iterable[tuple[str, str, str | None]] = (),
        exclude: Iterable[str] = (),
        roots: Iterable[str] = (),
    ) -> RulesFingerprint:
        merged: dict[str, set[str]] = {}
        for name, patterns in layers:
            merged.setdefault(name, set()).update(patterns)
        return cls(
            forbid=tuple(sorted(set(forbid))),
            layers=tuple((name, tuple(sorted(pats))) for name, pats in sorted(merged.items())),
            required=tuple(sorted(set(required), key=_required_key)),
            exclude=tuple(sorted(set(exclude))),
            roots=tuple(sorted(set(roots))),
        )


def apply_rules_fingerprint(
    verdict: StrictVerdict,
    baseline: RulesFingerprint | None,
    current: RulesFingerprint | None,
    *,
    regenerate: str,
) -> StrictVerdict:
    """`verdict` with the weakened-rule findings, or the hint that there is no
    fingerprint to compare. `current` is None when no archy.yaml was found."""
    if baseline is None:
        # Without an archy.yaml, regenerating records no fingerprint either, so
        # the hint would repeat on every run and say nothing to do (#1186).
        if current is None:
            return verdict
        hint = (
            "baseline has no rules fingerprint; regenerate with "
            f"`{regenerate}` to catch a weakened archy.yaml"
        )
        return verdict.model_copy(update={"rules_hint": hint})
    extra = tuple(
        StrictFinding(kind="rule", modules=(), edges=(), detail=detail)
        for detail in weakened_rules(
            baseline, current or RulesFingerprint(), since=verdict.baseline
        )
    )
    if not extra:
        return verdict
    return verdict.model_copy(update={"findings": (*verdict.findings, *extra)})


def weakened_rules(
    baseline: RulesFingerprint, current: RulesFingerprint, *, since: str
) -> tuple[str, ...]:
    """Rules `current` dropped or made weaker than `baseline`.

    An added forbid, layer, required contract, or root is not a weakening.
    A wider layer pattern or required `source` is not one either. A wider
    `must_reach` is, because more modules then count as satisfying it. An
    added `exclude` entry is too, because it drops directories out of the scan.
    """
    notes = [
        *_weakened_forbids(baseline, current, since),
        *_type_only_left_out(baseline, current, since),
        *_weakened_layers(baseline, current, since),
        *_weakened_required(baseline, current, since),
        *_added_excludes(baseline, current, since),
        *_removed_roots(baseline, current, since),
    ]
    return tuple(sorted(notes))


def _weakened_forbids(
    baseline: RulesFingerprint, current: RulesFingerprint, since: str
) -> list[str]:
    current_forbid = set(current.forbid)
    return [
        f"forbid {src} -> {dst} removed since {since}"
        for src, dst in baseline.forbid
        if (src, dst) not in current_forbid
    ]


def _type_only_left_out(
    baseline: RulesFingerprint, current: RulesFingerprint, since: str
) -> list[str]:
    turned_on = current.type_only_left_out and not baseline.type_only_left_out
    if turned_on and current.forbid:
        return [f"forbid_exclude_type_checking_imports turned on since {since}"]
    return []


def _weakened_layers(
    baseline: RulesFingerprint, current: RulesFingerprint, since: str
) -> list[str]:
    notes: list[str] = []
    current_layers = dict(current.layers)
    for name, patterns in baseline.layers:
        if name not in current_layers:
            notes.append(f"layer {name} removed since {since}")
            continue
        notes.extend(
            f"layer {name} pattern {pattern} narrowed since {since}"
            for pattern in patterns
            if not any(_pattern_covers(wider, pattern) for wider in current_layers[name])
        )
    return notes


def _weakened_required(
    baseline: RulesFingerprint, current: RulesFingerprint, since: str
) -> list[str]:
    notes: list[str] = []
    for contract in baseline.required:
        if any(_required_covers(other, contract) for other in current.required):
            continue
        source, must, within = contract
        scope = f" within {within}" if within is not None else ""
        notes.append(f"required {source}{scope} must reach {must} removed since {since}")
    return notes


def _added_excludes(baseline: RulesFingerprint, current: RulesFingerprint, since: str) -> list[str]:
    baseline_exclude = set(baseline.exclude)
    return [
        f"exclude {name} added since {since}"
        for name in current.exclude
        if name not in baseline_exclude
    ]


def _removed_roots(baseline: RulesFingerprint, current: RulesFingerprint, since: str) -> list[str]:
    current_roots = set(current.roots)
    return [
        f"root {name} removed since {since}" for name in baseline.roots if name not in current_roots
    ]


def _required_key(contract: tuple[str, str, str | None]) -> tuple[str, str, bool, str]:
    source, must, within = contract
    return (source, must, within is None, within or "")


def _required_covers(
    current: tuple[str, str, str | None], baseline: tuple[str, str, str | None]
) -> bool:
    """True when `current` obliges at least what `baseline` did.

    A wider source or `within` obliges more modules. A narrower `must_reach`
    is harder to satisfy, so it still enforces the old target.
    """
    c_source, c_must, c_within = current
    b_source, b_must, b_within = baseline
    return (
        _source_covers(c_source, b_source)
        and _pattern_covers(b_must, c_must)
        and _within_covers(c_within, b_within)
    )


def _source_covers(wider: str, narrower: str) -> bool:
    if wider == ENTRYPOINTS_SOURCE or narrower == ENTRYPOINTS_SOURCE:
        return wider == narrower
    return _pattern_covers(wider, narrower)


def _within_covers(wider: str | None, narrower: str | None) -> bool:
    # None means every derived entrypoint. A written `within` covers fewer.
    if wider is None:
        return True
    if narrower is None:
        return False
    return _pattern_covers(wider, narrower)


def _pattern_covers(wider: str, narrower: str) -> bool:
    """True when every qualname matching `narrower` also matches `wider`.

    The language is the dotted glob `load_config` accepts: a literal segment,
    `*` for one segment, `**` for zero or more.
    """
    if wider == narrower:
        return True
    return _segments_cover(tuple(wider.split(".")), tuple(narrower.split(".")))


def _segments_cover(wider: tuple[str, ...], narrower: tuple[str, ...]) -> bool:
    # `**` on the wide side consumes one narrow token and stays. A narrow `**`
    # is one token here because the wide `**` can match the whole run it
    # stands for; the tokens after it still have to line up.
    @cache
    def cover(i: int, j: int) -> bool:
        if j == len(narrower):
            return all(part == "**" for part in wider[i:])
        if i == len(wider):
            return False
        if wider[i] == "**":
            return cover(i + 1, j) or cover(i, j + 1)
        return _token_covers(wider[i], narrower[j]) and cover(i + 1, j + 1)

    return cover(0, 0)


def _token_covers(wider: str, narrower: str) -> bool:
    """One non-`**` wide token against one narrow token."""
    if narrower == "**":
        return False
    if narrower == "*":
        return wider == "*"
    return wider in ("*", narrower)


def module_paths_for(graph, root: Path) -> dict[str, str]:
    """Each internal module's file, relative to `root` when it sits under it."""
    resolved = root.resolve()
    out: dict[str, str] = {}
    for node, data in graph.nodes(data=True):
        raw = data.get("path")
        if not raw:
            continue
        path = Path(raw).resolve()
        out[node] = str(path.relative_to(resolved)) if path.is_relative_to(resolved) else str(path)
    return out
