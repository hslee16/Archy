"""A committed baseline that still records findings the tree has fixed (#1182).

`diff --baseline FILE` carries every finding the file records. When one has been
fixed the file is stale: the fix is not locked in, and the finding can come back
as "carried". `with_stale_baseline` says so on a diff report, and `shrunk` is
what `archy snapshot --shrink-only` writes: the baseline minus what is resolved,
never a finding it did not already carry.

Function smells are left as recorded; regenerate with `--with-smells` for those.

archy:owns        shrink_command, shrunk, stale_findings, with_stale_baseline
archy:mirrored-by with_stale_baseline -> archy.cli_history, archy.mcp_runs_diff
"""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import TypeVar

from archy.diff import DiffReport, Snapshot, StaleBaseline, compute_diff

_T = TypeVar("_T")


def stale_findings(report: DiffReport) -> int:
    """How many cycle, layer and required-reach findings `report` calls resolved.

    SDP findings are not counted: a findings-only baseline records none, and that
    is the only baseline that can be stale.
    """
    return sum(
        len(group.resolved)
        for group in (report.cycles, report.violations, report.required_violations)
    )


def shrink_command(root: Path, target: Path) -> str:
    """The command that rewrites `target` without the findings that are fixed."""
    return f"archy snapshot {shlex.quote(str(root))} --shrink-only --out {shlex.quote(str(target))}"


def with_stale_baseline(
    report: DiffReport, baseline: Snapshot, *, root: Path, target: Path | None
) -> DiffReport:
    """`report`, naming the fixed findings a committed findings-only baseline still holds.

    A full snapshot is regenerated wholesale and a `--since` baseline is read
    from git (`target` is None), so neither has a stale file to name.
    """
    if target is None or not baseline.findings_only:
        return report
    count = stale_findings(report)
    if count == 0:
        return report
    command = shrink_command(root, target)
    note = (
        f"{count} finding(s) in the baseline no longer exist; "
        f"regenerate it to keep them fixed: {command}"
    )
    return report.model_copy(
        update={"stale_baseline": StaleBaseline(findings=count, command=command, note=note)}
    )


def shrunk(baseline: Snapshot, current: Snapshot) -> tuple[Snapshot, int]:
    """`baseline` without its resolved findings, and how many that dropped.

    Resolved is `compute_diff`'s verdict, including its refusal to call a
    finding fixed when it cannot vouch for it, so nothing is dropped on a guess
    and nothing in `current` is ever added.
    """
    report = compute_diff(baseline, current)
    keep = baseline.model_copy(
        update={
            "cycles": _without(baseline.cycles, report.cycles.resolved),
            "violations": _without(baseline.violations, report.violations.resolved),
            "required_violations": _without(
                baseline.required_violations, report.required_violations.resolved
            ),
        }
    )
    return keep, stale_findings(report)


def _without(rows: tuple[_T, ...], gone: tuple[_T, ...]) -> tuple[_T, ...]:
    return tuple(row for row in rows if row not in gone)
