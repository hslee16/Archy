"""Which findings a comparison gained and which it lost.

Each finding has an identity (a cycle's members, a violation's rule and ends).
`renamed` gives a baseline module's name on the current side when the caller
knows it, so a finding on a renamed module is the same finding (#1818).

archy:owns        cycle_set_diff, reach_violation_set_diff, same_name,
                  sdp_violation_set_diff, violation_set_diff
"""

from __future__ import annotations

from collections.abc import Callable, Hashable
from typing import TypeVar

from archy.cycles import Cycle
from archy.diff_models import (
    CycleSetDiff,
    ReachViolationSetDiff,
    SdpViolationSetDiff,
    ViolationSetDiff,
)
from archy.layers_models import ReachViolation, SdpViolation, Violation


def same_name(name: str) -> str:
    """No rename is known: a module is called what it was."""
    return name


_T = TypeVar("_T")


def _added_resolved(
    baseline: tuple[_T, ...],
    current: tuple[_T, ...],
    key: Callable[[_T], Hashable],
    was: Callable[[_T], Hashable] | None = None,
) -> tuple[tuple[_T, ...], tuple[_T, ...]]:
    """Split two snapshots into (added, resolved) by identity ``key``.

    ``was`` keys a baseline row when its modules have other names now (#1818).
    """
    was = was or key
    baseline_keys = {was(v) for v in baseline}
    current_keys = {key(v) for v in current}
    return (
        tuple(v for v in current if key(v) not in baseline_keys),
        tuple(v for v in baseline if was(v) not in current_keys),
    )


def cycle_set_diff(
    baseline: tuple[Cycle, ...],
    current: tuple[Cycle, ...],
    removed: frozenset[str] = frozenset(),
    renamed: Callable[[str], str] = same_name,
) -> CycleSetDiff:
    def now(cycle: Cycle) -> frozenset[str]:
        """The baseline cycle's members as `current` names them."""
        return frozenset(renamed(m) for m in cycle.modules)

    added, gone = _added_resolved(baseline, current, lambda c: frozenset(c.modules), now)
    grown, resolved = _grown_resolved(added, gone, now)
    members = {m for c in resolved for m in c.modules}
    gained, lost = _import_time_changed({now(c): c for c in baseline}, current)
    return CycleSetDiff(
        became_import_time=gained,
        became_deferred=lost,
        added=added,
        resolved=resolved,
        grown=grown,
        removed_modules=tuple(sorted(members & removed)),
    )


def _import_time_changed(
    before: dict[frozenset[str], Cycle], current: tuple[Cycle, ...]
) -> tuple[tuple[Cycle, ...], tuple[Cycle, ...]]:
    """The cycles on both sides that gained an import-time path, and that lost it."""
    changed = [c for c in current if _import_time_moved(before.get(frozenset(c.modules)), c)]
    return (
        tuple(c for c in changed if c.import_time),
        tuple(c for c in changed if not c.import_time),
    )


def _import_time_moved(was: Cycle | None, cycle: Cycle) -> bool:
    if was is None or not was.import_time_known:
        return False
    return was.import_time is not cycle.import_time


def _grown_resolved(
    added: tuple[Cycle, ...], gone: tuple[Cycle, ...], now: Callable[[Cycle], frozenset[str]]
) -> tuple[tuple[Cycle, ...], tuple[Cycle, ...]]:
    """Split the baseline cycles that are gone into those inside a larger new one, and
    those resolved."""
    larger = [frozenset(c.modules) for c in added]
    grown = tuple(c for c in gone if any(now(c) < members for members in larger))
    return grown, tuple(c for c in gone if c not in grown)


def violation_set_diff(
    baseline: tuple[Violation, ...],
    current: tuple[Violation, ...],
    removed: frozenset[str] = frozenset(),
    renamed: Callable[[str], str] = same_name,
) -> ViolationSetDiff:
    added, resolved = _added_resolved(
        baseline,
        current,
        lambda v: (v.rule.from_layer, v.rule.to_layer, v.source, v.target),
        lambda v: (v.rule.from_layer, v.rule.to_layer, renamed(v.source), renamed(v.target)),
    )
    ends = {m for v in resolved for m in (v.source, v.target)}
    return ViolationSetDiff(
        added=added, resolved=resolved, removed_modules=tuple(sorted(ends & removed))
    )


def reach_violation_set_diff(
    baseline: tuple[ReachViolation, ...],
    current: tuple[ReachViolation, ...],
    renamed: Callable[[str], str] = same_name,
) -> ReachViolationSetDiff:
    # Identity is (rule, offending module). `detail` is derived text, so keying
    # on it would make a reworded message read as resolved-plus-added.
    def _key(v: ReachViolation) -> tuple[str, str, str, str]:
        return (v.rule.source, v.rule.within or "", v.rule.must_reach, v.module or "")

    # A rule that is dead NOW (one `module=None` row) evaluated no module, so
    # its baseline failures are unknown, not fixed. Reporting them as resolved
    # would tell the reader an unreadable pyproject.toml repaired the code. The
    # reverse needs no guard: a rule coming back to life reports its failures as
    # added, which over-reports and is the safe direction.
    dead_now = {_key(v)[:3] for v in current if v.module is None}

    def _was(v: ReachViolation) -> tuple[str, str, str, str]:
        return (*_key(v)[:3], renamed(v.module or ""))

    added, gone = _added_resolved(baseline, current, _key, _was)
    resolved = tuple(v for v in gone if _key(v)[:3] not in dead_now)
    return ReachViolationSetDiff(added=added, resolved=resolved)


def sdp_violation_set_diff(
    baseline: tuple[SdpViolation, ...],
    current: tuple[SdpViolation, ...],
    renamed: Callable[[str], str] = same_name,
) -> SdpViolationSetDiff:
    added, resolved = _added_resolved(
        baseline,
        current,
        lambda v: (v.source, v.target),
        lambda v: (renamed(v.source), renamed(v.target)),
    )
    return SdpViolationSetDiff(added=added, resolved=resolved)
