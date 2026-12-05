"""The work behind the score and trend tools.

archy:owns        run_score, run_trend
archy:mirrored-by run_score -> archy.mcp_runs, archy.mcp_tools_check,
                  run_trend -> archy.mcp_runs, archy.mcp_tools_check
"""

from __future__ import annotations

import warnings
from pathlib import (
    Path,
)

from archy.graph import (
    zero_modules_reason,
)
from archy.history import (
    append as append_history,
)
from archy.history import (
    git_metadata,
    read_with_skipped,
    row_from_score,
    score_gate,
)
from archy.mcp_payloads import (
    ScoreGate,
    ScorePayload,
    TrendRow,
    TrendRowInputs,
    TrendRowScore,
)
from archy.mcp_runs_core import (
    _load_scored,
    score_components,
)


def run_score(
    path: Path,
    *,
    internal_only: bool,
    record: bool,
    strict: bool,
    strict_tolerance: float,
) -> ScorePayload:
    if not 0.0 <= strict_tolerance <= 1.0:
        raise ValueError(f"strict_tolerance must be in [0, 1]; got {strict_tolerance}")

    graph, score = _load_scored(path, internal_only=internal_only)
    if score.inputs.module_count == 0 and (record or strict):
        raise ValueError(
            f"{zero_modules_reason(path, 'scored', graph.graph.get('unreadable_dirs', ()))}; "
            "refusing to "
            f"{'record' if record else 'gate against history'}"
        )
    history_path = path / ".archy" / "history.jsonl"

    gate = (
        _score_gate(
            history_path,
            score.overall,
            strict_tolerance,
            internal_only=internal_only,
            record=record,
        )
        if strict
        else None
    )

    if record:
        commit, branch = git_metadata(path)
        append_history(
            history_path,
            row_from_score(score, commit=commit, branch=branch, internal_only=internal_only),
        )

    return ScorePayload(
        overall=score.overall,
        components=score_components(score),
        inputs=score.inputs,
        gate=gate,
        namespace_gaps=tuple(graph.graph.get("namespace_gaps", ())),
        unreadable_dirs=tuple(graph.graph.get("unreadable_dirs", ())),
        unparsed_files=tuple(graph.graph.get("unparsed_files", ())),
    )


def _score_gate(
    history_path: Path, current: float, tolerance: float, *, internal_only: bool, record: bool
) -> ScoreGate:
    return ScoreGate(
        **score_gate(history_path, current, tolerance, internal_only=internal_only, record=record)
    )


def run_trend(path: Path, *, last_n: int) -> list[TrendRow]:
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
    return [
        TrendRow(
            timestamp=r.timestamp,
            commit=r.commit,
            branch=r.branch,
            internal_only=r.internal_only,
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
    ]
