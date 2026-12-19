"""The baseline for `archy diff --since REF`: a snapshot of the project at a git ref (#905).

The ref is extracted into a temporary directory (`gitcheckout`), scanned the way
the current tree is, and snapshotted; the directory is gone when this returns or
raises. Same snapshot, same `compute_diff`: only where the baseline comes from
changes.

archy:owns        baseline_at_ref
archy:mirrored-by baseline_at_ref -> archy.cli_history, archy.mcp_runs_diff,
                  archy.score_compare
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from archy.diff import Snapshot, take_snapshot
from archy.gitcheckout import checkout_at
from archy.gitlog import git_visible_python
from archy.graph import scanning_ref
from archy.health import python_files
from archy.layers import discover_config
from archy.layers_config import health_rules
from archy.smell_diff import collect_smells

# `(project folder) -> (internal-only graph, full graph)`, the CLI's and MCP's own scan.
LoadPair = Callable[[Path], tuple]


# `(project folder) -> archy.yaml's scan options`, so smells cover the same files.
ScanOptions = Callable[[Path], dict]


def _never_in_a_ref(path: Path, scan: ScanOptions) -> frozenset[str]:
    """Python files on disk that git neither tracks nor would add (ignored, submodules).

    The checkout carries them so the graph sides match (#1231), but the current
    side's smells already leave them out, so the baseline's must too.
    """
    return frozenset(python_files(path, scan(path))) - git_visible_python(path)


def baseline_at_ref(path: Path, ref: str, load_pair: LoadPair, scan: ScanOptions) -> Snapshot:
    """A snapshot of `path` as it was at `ref`; ValueError names why that is impossible."""
    with checkout_at(path, ref) as base, scanning_ref(ref):
        graph, full = load_pair(base)
        snapshot = take_snapshot(graph, config_path=discover_config(base), reach_graph=full)
        only = frozenset(python_files(base, scan(base))) - _never_in_a_ref(path, scan)
        smells = collect_smells(base, only=only, thresholds=health_rules(base), **scan(base))
        return snapshot.model_copy(update={"smells": smells})
