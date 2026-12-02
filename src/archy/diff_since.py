"""The baseline for `archy diff --since REF`: a snapshot of the project at a git ref (#905).

The ref is extracted into a temporary directory (`gitcheckout`), scanned the way
the current tree is, and snapshotted; the directory is gone when this returns or
raises. Same snapshot, same `compute_diff`: only where the baseline comes from
changes.

archy:owns        baseline_at_ref
archy:mirrored-by baseline_at_ref -> archy.cli_history, archy.mcp_runs_check
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from archy.diff import Snapshot, take_snapshot
from archy.gitcheckout import checkout_at
from archy.layers import discover_config

# `(project folder) -> (internal-only graph, full graph)`, the CLI's and MCP's own scan.
LoadPair = Callable[[Path], tuple]


def baseline_at_ref(path: Path, ref: str, load_pair: LoadPair) -> Snapshot:
    """A snapshot of `path` as it was at `ref`; ValueError names why that is impossible."""
    with checkout_at(path, ref) as base:
        graph, full = load_pair(base)
        return take_snapshot(graph, config_path=discover_config(base), reach_graph=full)
