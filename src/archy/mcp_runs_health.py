"""The work behind the health tool.

archy:owns        run_health
archy:mirrored-by run_health -> archy.mcp_runs, archy.mcp_tools_health
"""

from __future__ import annotations

from pathlib import Path

from archy.health import compute_health
from archy.layers_config import health_thresholds
from archy.mcp_payloads import HealthPayload
from archy.scan_config import graph_kwargs


def run_health(
    path: Path,
    *,
    files: tuple[str, ...] = (),
    include_tests: bool = False,
    since: str | None = None,
    churn: bool = False,
) -> HealthPayload:
    """Per-function smells for archy_health.

    A `files` entry matching nothing, a `since` that is not a git commit, and a
    `since` outside a git repository all raise ValueError with the reason, as does `churn`
    outside git history and a `# archy: disable=` comment naming no smell.
    """
    report = compute_health(
        path,
        files=files,
        include_tests=include_tests,
        since=since,
        churn=churn,
        thresholds=health_thresholds(path),
        **graph_kwargs(path),
    )
    return HealthPayload(
        files=report.files,
        findings=report.findings,
        skipped=report.skipped,
        notes=report.notes,
        suppressed=report.suppressed,
        since=report.since,
        since_removed=report.since_removed,
        unreadable_dirs=report.unreadable_dirs,
        loosened=report.loosened,
    )
