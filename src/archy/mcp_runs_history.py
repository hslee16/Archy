"""The work behind `archy_score(view='history')`: past runs, read from the log.

archy:owns        run_trend
archy:mirrored-by run_trend -> archy.mcp_runs, archy.mcp_runs_check
"""

from __future__ import annotations

import warnings
from pathlib import Path

from archy.history import read_with_skipped
from archy.mcp_payloads import TrendPage, TrendRow, TrendRowInputs, TrendRowScore


def run_trend(path: Path, *, last_n: int) -> TrendPage:
    if last_n < 1:
        raise ValueError(f"last_n must be >= 1; got {last_n}")
    history_path = path / ".archy" / "history.jsonl"
    rows, skipped = read_with_skipped(history_path)
    if skipped:
        warnings.warn(
            f"{skipped} unreadable record(s) skipped in {history_path}",
            UserWarning,
            stacklevel=2,
        )
    window = rows[-last_n:]
    page = tuple(
        TrendRow(
            timestamp=r.timestamp,
            commit=r.commit,
            branch=r.branch,
            committed_at=r.committed_at,
            internal_only=r.internal_only,
            archy_version=r.archy_version,
            score=TrendRowScore(
                overall=r.overall,
                modularity=r.modularity,
                acyclicity=r.acyclicity,
                depth=r.depth,
                equality=r.equality,
                complexity=r.complexity,
            ),
            inputs=TrendRowInputs(
                module_count=r.module_count,
                edge_count=r.edge_count,
                cycle_count=r.cycle_count,
                tangle_ratio=r.tangle_ratio,
                max_depth=r.max_depth,
                community_count=r.community_count,
            ),
        )
        for r in window
    )
    return TrendPage(rows=page, total=len(rows))
