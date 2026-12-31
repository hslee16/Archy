"""What a smell inventory records, and which smells a change gained and cleared (#872).

Collecting an inventory from a tree is `archy.smell_diff`; nothing here reads a
file or runs a detector.

**Which findings are the same one.** A function is recognised by the fingerprint
of its body (`FunctionFeatures.concrete_hash`: the tokens as written, ignoring
layout and comments) and its parameter names (a leading `self`/`cls` aside). A
move to another file keeps the finding when both match and so does the qualified
name. A rename keeps it when both match and the body is not trivial
(`FunctionFeatures.is_trivial`: no branch, call, block or nested def), because
`pass`, `...` or `return None` say nothing about which function this is. An edit
changes the fingerprint, so a finding is also carried when the same file still has
the same function name with the same smell; without that, every edit to an already
flagged function would read as a new smell. Findings pair one to one, in this
order: unchanged, moved, renamed, edited in place. A function renamed or moved AND
edited (body or parameters) in one change shows as one cleared and one gained.

What remains: two functions with the same non-trivial body and parameter names are
indistinguishable, so deleting one and adding the other reads as a rename.

A carried finding whose measured value grew is still carried.

**Possibly moved (#1467).** A function moved to another file AND edited reads as one
cleared plus one gained. When a gained and a cleared finding share the smell, the
function name and the parameter names but sit in different files, the pair is listed
in `SmellDiff.possibly_moved`. Nothing is paired off or dropped: both findings stay in
`gained` and `cleared`, so the totals are what they were, and the label claims no
identity (no similarity threshold is involved).

archy:owns        PossibleMove, SmellDiff, SmellInventory, SmellRecord, WorsenedSmell,
                  compare_smells, smells_from_raw, unreadable_baseline
archy:mirrored-by SmellDiff -> archy.cli_render_history, archy.diff,
                  archy.diff_summary, archy.score_compare_models, archy.strict_smells,
                  SmellInventory -> archy.diff, archy.smell_diff
"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from collections.abc import Callable, Hashable

from pydantic import BaseModel, ConfigDict, ValidationError, computed_field

from archy.health_models import COMPLEX_METHOD_NOTE, MODULE_SCOPE, Finding, SkippedFile
from archy.smell_thresholds import HealthRules, PathLimits, Thresholds, as_rules

NO_SMELL_DATA = (
    "the baseline records no smell data (an older archy wrote it); re-run `archy snapshot`, "
    "or compare with a git ref (`--since REF`, MCP `since`)"
)
FINDINGS_ONLY_NO_SMELLS = (
    "a --findings-only baseline records no smells; compare with a git ref "
    "(`--since REF`, MCP `since`)"
)
# Names each smell the two sides set differently, so the reason is not just "different".
OTHER_THRESHOLDS = (
    "the baseline used different smell thresholds than `archy.yaml` sets now ({diff}); "
    "re-run `archy snapshot`"
)
OTHER_DETECTOR = "the baseline used a different smell detector; re-run `archy snapshot`"
# Stands for any stored version that is not this one, a missing one included.
_UNREAD_DETECTOR = 0

# Bump when the same source can give different records: a detector or threshold
# rule, the body fingerprint or the signature. `tests/test_diff_smells.py` pins
# the records of a sample, so such a change cannot land without it.
DETECTOR_VERSION = 6


class SmellRecord(BaseModel):
    """One finding as a snapshot stores it: what it is, and which body it was found in."""

    model_config = ConfigDict(frozen=True)

    finding: Finding
    fingerprint: str
    signature: str
    trivial: bool
    suppressed: bool = False


class SmellInventory(BaseModel):
    """Every smell in a tree at one moment, and the files that could not be measured."""

    model_config = ConfigDict(frozen=True)

    thresholds: Thresholds
    # The `health.paths` sections the scan measured under (#873); empty for a baseline
    # taken before they existed, which is the same measurement as having none.
    sections: tuple[PathLimits, ...] = ()
    detector: int = DETECTOR_VERSION
    records: tuple[SmellRecord, ...] = ()
    skipped: tuple[SkippedFile, ...] = ()

    @classmethod
    def empty(cls, rules: HealthRules) -> SmellInventory:
        """An inventory with no records, carrying `rules` as the limits it stands for."""
        return cls(thresholds=rules.default, sections=rules.sections)

    @property
    def rules(self) -> HealthRules:
        return HealthRules(default=self.thresholds, sections=self.sections)


class PossibleMove(BaseModel):
    """A gained and a cleared finding that may be one function, moved and edited."""

    model_config = ConfigDict(frozen=True)

    smell: str
    function: str
    cleared_path: str
    gained_path: str


class WorsenedSmell(BaseModel):
    """A carried finding whose measured value went up. Over its threshold
    before and after, so it is neither gained nor cleared (#1910)."""

    model_config = ConfigDict(frozen=True)

    path: str
    line: int
    function: str
    smell: str
    unit: str
    before: int | float
    after: int | float


class SmellDiff(BaseModel):
    """Smells gained and cleared since the baseline. Empty lists mean "none" only
    when `compared` is true."""

    model_config = ConfigDict(frozen=True)

    gained: tuple[Finding, ...] = ()
    cleared: tuple[Finding, ...] = ()
    # Findings a `# archy: disable=` comment now hides. Not cleared: the code
    # still has them.
    newly_suppressed: tuple[Finding, ...] = ()
    # Findings a removed `# archy: disable=` comment now exposes. Not gained:
    # the baseline already carried them, but the change makes them actionable.
    newly_unsuppressed: tuple[Finding, ...] = ()
    # Gained and cleared findings that look like one function moved to another file
    # and edited. A label only: both stay in `gained` and `cleared` (#1467).
    possibly_moved: tuple[PossibleMove, ...] = ()
    # Carried findings whose value rose. Reported only: no flag fails on them.
    worsened: tuple[WorsenedSmell, ...] = ()
    # Files unreadable on either side. A finding is not called gained or cleared
    # when the other side could not read its file.
    skipped: tuple[SkippedFile, ...] = ()
    not_compared: str | None = None
    notes: tuple[str, ...] = ()

    @computed_field  # a plain property would be dropped by `model_dump()`
    @property
    def compared(self) -> bool:
        return self.not_compared is None


def smells_from_raw(raw: object) -> SmellInventory | None:
    """A stored snapshot's `smells`; None when it records none.

    The detector version is read before anything else: another version may store
    another shape, so its records are not read, only reported as not comparable.
    """
    if raw is None:
        return None
    if isinstance(raw, dict) and ("detector", DETECTOR_VERSION) not in raw.items():
        return SmellInventory(thresholds=Thresholds(), detector=_UNREAD_DETECTOR)
    try:
        return SmellInventory.model_validate(raw)
    except ValidationError as exc:
        raise ValueError("smell data does not match a snapshot") from exc


def unreadable_baseline(
    baseline: SmellInventory | None, limits: Thresholds | HealthRules | None = None
) -> bool:
    """Whether no tree measured now, at `limits` (the defaults), could be compared with it."""
    return baseline is None or bool(
        _measured_differently(baseline, SmellInventory.empty(as_rules(limits)))
    )


def compare_smells(
    baseline: SmellInventory | None, current: SmellInventory, *, findings_only: bool = False
) -> SmellDiff:
    """`current` against `baseline`, or why the two cannot be compared."""
    if baseline is None:
        return SmellDiff(not_compared=FINDINGS_ONLY_NO_SMELLS if findings_only else NO_SMELL_DATA)
    if changed := _measured_differently(baseline, current):
        return SmellDiff(not_compared=changed)
    pairs, old, new, guessed = _pair(list(baseline.records), list(current.records))
    # A finding is not called new or gone when the other side could not read its file.
    new = _outside(new, baseline.skipped)
    old = _outside(old, current.skipped)
    hidden, exposed = _suppression_changes(pairs)
    gained = [r for r in new if not r.suppressed]
    cleared = [r for r in old if not r.suppressed]
    return SmellDiff(
        gained=_findings(gained),
        cleared=_findings(cleared),
        possibly_moved=_possibly_moved(cleared, gained),
        worsened=_worsened(pairs, guessed),
        newly_suppressed=_findings([*hidden, *(r for r in new if r.suppressed)]),
        newly_unsuppressed=_findings(exposed),
        skipped=_by_path(*baseline.skipped, *current.skipped),
        notes=(COMPLEX_METHOD_NOTE,),
    )


def _suppression_changes(
    pairs: list[tuple[SmellRecord, SmellRecord]],
) -> tuple[list[SmellRecord], list[SmellRecord]]:
    """Carried findings that gained a suppression, and those that lost one."""
    hidden = [now for before, now in pairs if now.suppressed and not before.suppressed]
    exposed = [now for before, now in pairs if before.suppressed and not now.suppressed]
    return hidden, exposed


def _worsened(
    pairs: list[tuple[SmellRecord, SmellRecord]], guessed: set[int]
) -> tuple[WorsenedSmell, ...]:
    """Every smell is flagged above a limit, so a higher value is a worse one.
    A suppressed finding is left out: it is not acted on, or is listed as exposed.
    So is a `guessed` record, where two values would not be of one function."""
    rose = sorted(
        (
            (before.finding, now.finding)
            for before, now in pairs
            if not (before.suppressed or now.suppressed)
            and id(now) not in guessed
            and now.finding.value > before.finding.value
        ),
        key=lambda pair: _finding_order(pair[1]),
    )
    return tuple(
        WorsenedSmell(
            path=now.path,
            line=now.line,
            function=now.function,
            smell=now.smell,
            unit=now.unit,
            before=before.value,
            after=now.value,
        )
        for before, now in rose
    )


def _possibly_moved(
    cleared: list[SmellRecord], gained: list[SmellRecord]
) -> tuple[PossibleMove, ...]:
    """Cleared and gained records with one smell, name and signature in different files.

    Paired one to one in report order, through the same pass the carried findings use,
    so a name that recurs is not labelled twice. The same file cannot pair here:
    `_edited` already matched a name and smell within one file, so a leftover cleared
    finding is always in another.
    """
    pairs, _ = _pair_by(_same_function, _functions_only(cleared), _functions_only(gained))
    return tuple(
        PossibleMove(
            smell=now.finding.smell,
            function=now.finding.function,
            cleared_path=before.finding.path,
            gained_path=now.finding.path,
        )
        for before, now in pairs
    )


def _functions_only(records: list[SmellRecord]) -> list[SmellRecord]:
    """In report order, without the per-file findings: two files share no identity."""
    return sorted((r for r in records if r.finding.function != MODULE_SCOPE), key=_report_order)


def _same_function(r: SmellRecord) -> Hashable:
    return (r.finding.smell, r.finding.function, r.signature)


def _finding_order(f: Finding) -> tuple[str, int, str, str]:
    """The order findings are listed in; pairing follows it so the two never drift."""
    return (f.path, f.line, f.smell, f.function)


def _report_order(r: SmellRecord) -> tuple[str, int, str, str]:
    return _finding_order(r.finding)


def _measured_differently(baseline: SmellInventory, current: SmellInventory) -> str | None:
    if baseline.detector != current.detector:
        return OTHER_DETECTOR
    if named := current.rules.differences(baseline.rules):
        return OTHER_THRESHOLDS.format(diff="; ".join(named))
    return None


def _outside(records: list[SmellRecord], skipped: tuple[SkippedFile, ...]) -> list[SmellRecord]:
    unread = {s.path for s in skipped}
    return [r for r in records if r.finding.path not in unread]


def _by_path(*skipped: SkippedFile) -> tuple[SkippedFile, ...]:
    """One entry per file, sorted; the later (current) reason wins."""
    latest = {s.path: s for s in skipped}
    return tuple(latest[path] for path in sorted(latest))


def _findings(records) -> tuple[Finding, ...]:
    return tuple(sorted((r.finding for r in records), key=_finding_order))


_Key = Callable[[SmellRecord], Hashable]


def _unchanged(r: SmellRecord) -> Hashable:
    f = r.finding
    return (f.smell, r.fingerprint, f.path, f.function)


def _moved(r: SmellRecord) -> Hashable:
    if not r.fingerprint:
        return None
    return (r.finding.smell, r.fingerprint, r.signature, r.finding.function)


def _renamed(r: SmellRecord) -> Hashable:
    if not r.fingerprint or r.trivial:
        return None
    return (r.finding.smell, r.fingerprint, r.signature)


def _identical(r: SmellRecord) -> Hashable:
    """`_unchanged` with the parameter names: tells apart twins of one body, such
    as `@overload` stubs, however they are ordered."""
    return (_unchanged(r), r.signature)


def _edited(r: SmellRecord) -> Hashable:
    f = r.finding
    return (f.smell, f.path, f.function)


def _suppressed_same_function(r: SmellRecord) -> Hashable:
    """A suppressed record by what it hides, not by the body it was found in (#1316).

    A function that is moved and edited at once matches no other pass, and an
    unmatched suppressed record is listed as newly suppressed although the change
    added no directive. The smell stays in the key: a different smell hidden at the
    same name is a new suppression, not the old one carried.
    """
    if not r.suppressed:
        return None
    return _same_function(r)


# Strongest evidence first: a renamed function must claim its old finding before
# a new function that took over the old name can. Suppressed records pair last,
# on the weaker identity, because only they can hide a finding without adding one.
_PASSES: tuple[_Key, ...] = (
    _identical,
    _unchanged,
    _moved,
    _renamed,
    _edited,
    _suppressed_same_function,
)


def _pair(
    old: list[SmellRecord], new: list[SmellRecord]
) -> tuple[list[tuple[SmellRecord, SmellRecord]], list[SmellRecord], list[SmellRecord], set[int]]:
    """`(pairs, unmatched old, unmatched new, guessed)`, each record used at most once.

    `guessed` holds the `id` of each current record that a pass could only pair by
    position: several leftovers shared its key, as two functions of one name do.
    """
    pairs: list[tuple[SmellRecord, SmellRecord]] = []
    guessed: set[int] = set()
    for key in _PASSES:
        if key in (_unchanged, _edited):
            shared = _shared(key, old) | _shared(key, new)
            guessed |= {id(r) for r in new if key(r) in shared}
        matched, new = _pair_by(key, old, new)
        taken = {id(before) for before, _ in matched}
        old = [r for r in old if id(r) not in taken]
        pairs.extend(matched)
    return pairs, old, new, guessed


def _shared(key: _Key, records: list[SmellRecord]) -> set[Hashable]:
    return {k for k, n in Counter(map(key, records)).items() if n > 1}


def _pair_by(
    key: _Key, old: list[SmellRecord], new: list[SmellRecord]
) -> tuple[list[tuple[SmellRecord, SmellRecord]], list[SmellRecord]]:
    """One pass: `(pairs, new records still unmatched)`. A None key matches nothing."""
    waiting: defaultdict[Hashable, deque[SmellRecord]] = defaultdict(deque)
    for record in old:
        waiting[key(record)].append(record)
    waiting.pop(None, None)
    pairs: list[tuple[SmellRecord, SmellRecord]] = []
    unmatched: list[SmellRecord] = []
    for record in new:
        candidates = waiting.get(key(record))
        if candidates:
            pairs.append((candidates.popleft(), record))
        else:
            unmatched.append(record)
    return pairs, unmatched
