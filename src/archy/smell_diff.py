"""Which function smells a change gained and cleared, for `archy diff` (#872, phase 1).

A report only: nothing here changes an exit code or a `passed`. Detection is
`archy health`'s (`archy.health.file_findings`), run over every `.py` file the
scan may read, tests included; against a git ref, only the files git tracks or
would add. Gained and cleared findings are listed
separately and never netted, so a change that swaps one smell for another shows
both.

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

archy:owns        SmellDiff, SmellInventory, SmellRecord, collect_smells,
                  compare_smells, smells_from_raw, with_smells
archy:mirrored-by SmellDiff -> archy.diff, archy.diff_summary,
                  with_smells -> archy.cli_history, archy.diff_since,
                  archy.mcp_runs_check
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Hashable
from functools import lru_cache
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ConfigDict, ValidationError, computed_field

from archy.complexity import FunctionFeatures, extract_function_features
from archy.gitlog import git_visible_python
from archy.health import (
    COMPLEX_METHOD_NOTE,
    Finding,
    SkippedFile,
    Thresholds,
    file_findings,
    python_files,
)

NO_SMELL_DATA = (
    "the baseline records no smell data (an older archy wrote it); re-run `archy snapshot`, "
    "or compare with a git ref (`--since REF`, MCP `since`)"
)
FINDINGS_ONLY_NO_SMELLS = (
    "a --findings-only baseline records no smells; compare with a git ref "
    "(`--since REF`, MCP `since`)"
)
OTHER_THRESHOLDS = "the baseline used different smell thresholds; re-run `archy snapshot`"
OTHER_DETECTOR = "the baseline used a different smell detector; re-run `archy snapshot`"

# Bump when the same source can give different records: a detector or threshold
# rule, the body fingerprint or the signature. `tests/test_diff_smells.py` pins
# the records of a sample, so such a change cannot land without it.
DETECTOR_VERSION = 1
_CACHED_FILES = 8192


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
    detector: int = DETECTOR_VERSION
    records: tuple[SmellRecord, ...] = ()
    skipped: tuple[SkippedFile, ...] = ()


class SmellDiff(BaseModel):
    """Smells gained and cleared since the baseline. Empty lists mean "none" only
    when `compared` is true."""

    model_config = ConfigDict(frozen=True)

    gained: tuple[Finding, ...] = ()
    cleared: tuple[Finding, ...] = ()
    # Findings a `# archy: disable=` comment now hides. Not cleared: the code
    # still has them.
    newly_suppressed: tuple[Finding, ...] = ()
    # Files unreadable on either side. A finding is not called gained or cleared
    # when the other side could not read its file.
    skipped: tuple[SkippedFile, ...] = ()
    not_compared: str | None = None
    notes: tuple[str, ...] = ()

    @computed_field  # a plain property would be dropped by `model_dump()`
    @property
    def compared(self) -> bool:
        return self.not_compared is None


_Snap = TypeVar("_Snap", bound=BaseModel)


def with_smells(
    snapshot: _Snap,
    root: Path,
    scan_kwargs: dict,
    *,
    git_visible: bool = False,
) -> _Snap:
    """`snapshot` carrying the smells under `root`, the tree it was taken from.

    Set `git_visible` for a working tree compared with a git ref: a file the ref
    can never hold would otherwise report every smell in it as gained.
    """
    only = git_visible_python(root) if git_visible else None
    return snapshot.model_copy(update={"smells": collect_smells(root, only=only, **scan_kwargs)})


def smells_from_raw(raw: object) -> SmellInventory | None:
    """A stored snapshot's `smells`; None when it records none."""
    if raw is None:
        return None
    try:
        return SmellInventory.model_validate(raw)
    except ValidationError as exc:
        raise ValueError("smell data does not match a snapshot") from exc


def collect_smells(
    root: Path,
    *,
    only: frozenset[str] | None = None,
    thresholds: Thresholds | None = None,
    **scan_kwargs,
) -> SmellInventory:
    """The smells under `root`. A file that cannot be measured is recorded in
    `skipped` with the reason; it never raises, because `diff` fails nothing here.

    `scan_kwargs` are the `archy.yaml` scan options (`ignored_dirs`, `extra_roots`).
    """
    limits = thresholds or Thresholds()
    records: list[SmellRecord] = []
    skipped: list[SkippedFile] = []
    for rel, file in sorted(python_files(root, scan_kwargs).items()):
        if only is not None and rel not in only:
            continue
        try:
            records.extend(_source_records(file.read_text(encoding="utf-8"), rel, limits))
        # ValueError covers a directive naming no smell and undecodable bytes;
        # RecursionError, an expression too deep for the nesting walk.
        except (OSError, SyntaxError, ValueError, RecursionError) as exc:
            skipped.append(SkippedFile(path=rel, reason=f"{type(exc).__name__}: {exc}"))
    return SmellInventory(thresholds=limits, records=tuple(records), skipped=tuple(skipped))


# Most files are the same on both sides of a `--since` diff, and between two calls
# to the MCP server, so each (source, path, thresholds) is measured once.
@lru_cache(maxsize=_CACHED_FILES)
def _source_records(source: str, rel: str, limits: Thresholds) -> tuple[SmellRecord, ...]:
    found = file_findings(source, rel, limits)
    if not (found.kept or found.suppressed):
        return ()
    features = extract_function_features(source.encode("utf-8"))
    signatures = _signatures(source)
    return tuple(
        _record(finding, features.get(finding.line), signatures[finding.line], suppressed)
        for group, suppressed in ((found.kept, False), (found.suppressed, True))
        for finding in group
    )


def _record(
    finding: Finding, body: FunctionFeatures | None, signature: str, suppressed: bool
) -> SmellRecord:
    # No features means no fingerprint, and then only the name can match.
    body = body or FunctionFeatures()
    return SmellRecord(
        finding=finding,
        fingerprint=body.concrete_hash,
        signature=signature,
        trivial=body.is_trivial,
        suppressed=suppressed,
    )


def _signatures(source: str) -> dict[int, str]:
    """Each function's parameter names, keyed by its `def` line."""
    return {
        node.lineno: _parameter_names(node.args)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }


def _parameter_names(args: ast.arguments) -> str:
    """`a,b,*rest,**kw`. A leading `self`/`cls` is left out, so a method that
    becomes a module function without using it is still the same one."""
    positional = [a.arg for a in (*args.posonlyargs, *args.args)]
    if positional[:1] in (["self"], ["cls"]):
        positional = positional[1:]
    star = [f"*{args.vararg.arg}"] if args.vararg else []
    double = [f"**{args.kwarg.arg}"] if args.kwarg else []
    return ",".join([*positional, *star, *(a.arg for a in args.kwonlyargs), *double])


def compare_smells(
    baseline: SmellInventory | None, current: SmellInventory, *, findings_only: bool = False
) -> SmellDiff:
    """`current` against `baseline`, or why the two cannot be compared."""
    if baseline is None:
        return SmellDiff(not_compared=FINDINGS_ONLY_NO_SMELLS if findings_only else NO_SMELL_DATA)
    if changed := _measured_differently(baseline, current):
        return SmellDiff(not_compared=changed)
    pairs, old, new = _pair(list(baseline.records), list(current.records))
    # A finding is not called new or gone when the other side could not read its file.
    new = _outside(new, baseline.skipped)
    old = _outside(old, current.skipped)
    hidden = [now for before, now in pairs if now.suppressed and not before.suppressed]
    return SmellDiff(
        gained=_findings(r for r in new if not r.suppressed),
        cleared=_findings(r for r in old if not r.suppressed),
        newly_suppressed=_findings([*hidden, *(r for r in new if r.suppressed)]),
        skipped=_by_path(*baseline.skipped, *current.skipped),
        notes=(COMPLEX_METHOD_NOTE,),
    )


def _measured_differently(baseline: SmellInventory, current: SmellInventory) -> str | None:
    if baseline.detector != current.detector:
        return OTHER_DETECTOR
    if baseline.thresholds != current.thresholds:
        return OTHER_THRESHOLDS
    return None


def _outside(records: list[SmellRecord], skipped: tuple[SkippedFile, ...]) -> list[SmellRecord]:
    unread = {s.path for s in skipped}
    return [r for r in records if r.finding.path not in unread]


def _by_path(*skipped: SkippedFile) -> tuple[SkippedFile, ...]:
    """One entry per file, sorted; the later (current) reason wins."""
    latest = {s.path: s for s in skipped}
    return tuple(latest[path] for path in sorted(latest))


def _findings(records) -> tuple[Finding, ...]:
    return tuple(
        sorted((r.finding for r in records), key=lambda f: (f.path, f.line, f.smell, f.function))
    )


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


def _edited(r: SmellRecord) -> Hashable:
    f = r.finding
    return (f.smell, f.path, f.function)


# Strongest evidence first: a renamed function must claim its old finding before
# a new function that took over the old name can.
_PASSES: tuple[_Key, ...] = (_unchanged, _moved, _renamed, _edited)


def _pair(
    old: list[SmellRecord], new: list[SmellRecord]
) -> tuple[list[tuple[SmellRecord, SmellRecord]], list[SmellRecord], list[SmellRecord]]:
    """`(pairs, unmatched old, unmatched new)`, each record used at most once."""
    pairs: list[tuple[SmellRecord, SmellRecord]] = []
    for key in _PASSES:
        matched, new = _pair_by(key, old, new)
        taken = {id(before) for before, _ in matched}
        old = [r for r in old if id(r) not in taken]
        pairs.extend(matched)
    return pairs, old, new


def _pair_by(
    key: _Key, old: list[SmellRecord], new: list[SmellRecord]
) -> tuple[list[tuple[SmellRecord, SmellRecord]], list[SmellRecord]]:
    """One pass: `(pairs, new records still unmatched)`. A None key matches nothing."""
    waiting: dict[Hashable, list[SmellRecord]] = {}
    for record in old:
        waiting.setdefault(key(record), []).append(record)
    waiting.pop(None, None)
    pairs: list[tuple[SmellRecord, SmellRecord]] = []
    unmatched: list[SmellRecord] = []
    for record in new:
        candidates = waiting.get(key(record))
        if candidates:
            pairs.append((candidates.pop(0), record))
        else:
            unmatched.append(record)
    return pairs, unmatched
