"""The work behind the health tool.

archy:owns        run_health
archy:mirrored-by run_health -> archy.mcp_runs, archy.mcp_tools_health
"""

from __future__ import annotations

from pathlib import Path

from archy.health import compute_health
from archy.mcp_payloads import HealthPayload
from archy.scan_config import graph_kwargs


def run_health(
    path: Path, *, files: tuple[str, ...] = (), include_tests: bool = False
) -> HealthPayload:
    """Per-function smells for archy_health; a `files` entry matching nothing raises ValueError."""
    report = compute_health(path, files=files, include_tests=include_tests, **graph_kwargs(path))
    return HealthPayload(
        files=report.files,
        findings=report.findings,
        skipped=report.skipped,
        notes=report.notes,
    )
