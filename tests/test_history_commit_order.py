from __future__ import annotations

import json
from pathlib import Path

from archy.history import read, score_gate
from archy.render import render_trend_html
from archy.trend import render_text


def _row(overall: float, commit: str, committed_at: str | None) -> dict:
    row = {
        "timestamp": "2026-05-09T13:45:00Z",
        "commit": commit,
        "branch": "main",
        "internal_only": True,
        "score": {
            "overall": overall,
            "modularity": 0.6,
            "acyclicity": 0.5,
            "depth": 0.7,
            "equality": 0.4,
        },
        "inputs": {
            "module_count": 10,
            "edge_count": 20,
            "cycle_count": 1,
            "tangle_ratio": 0.2,
            "max_depth": 2,
            "community_count": 3,
        },
    }
    if committed_at is not None:
        row["committed_at"] = committed_at
    return row


def _swapped_history(tmp_path: Path) -> Path:
    history = tmp_path / "history.jsonl"
    newer = _row(0.8, "bbbbbbb", "2026-05-10T10:00:00Z")
    older = _row(0.4, "aaaaaaa", "2026-05-09T10:00:00Z")
    history.write_text(json.dumps(newer) + "\n" + json.dumps(older) + "\n", encoding="utf-8")
    return history


def test_readers_order_history_by_commit_time_not_file_order(tmp_path: Path):
    history = _swapped_history(tmp_path)
    rows = read(history)

    text = render_text(rows, last_n=10)
    assert "0.400 -> 0.800" in text

    assert [row.committed_at for row in rows] == [
        "2026-05-10T10:00:00Z",
        "2026-05-09T10:00:00Z",
    ]

    html = render_trend_html(rows, last_n=10)
    assert html.index("aaaaaaa") < html.index("bbbbbbb")

    gate = score_gate(
        history,
        current=0.7,
        tolerance=0.02,
        internal_only=True,
        record=False,
    )
    assert gate["previous"] == 0.8
    assert gate["passed"] is False


def test_rows_without_commit_time_keep_file_order(tmp_path: Path):
    history = tmp_path / "history.jsonl"
    first = _row(0.8, "bbbbbbb", None)
    second = _row(0.4, "aaaaaaa", None)
    history.write_text(json.dumps(first) + "\n" + json.dumps(second) + "\n", encoding="utf-8")

    assert [row.overall for row in read(history)] == [0.8, 0.4]
