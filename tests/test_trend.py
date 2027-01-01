from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy.cli import main
from archy.history import HistoryRow
from archy.trend import render_text, sparkline


def _row(
    overall: float, when: str = "2026-05-09T13:45:07Z", commit: str | None = "abc1234"
) -> HistoryRow:
    return HistoryRow(
        timestamp=when,
        commit=commit,
        branch="main",
        overall=overall,
        modularity=0.6,
        acyclicity=0.5,
        depth=0.7,
        equality=0.4,
        module_count=10,
        edge_count=20,
        cycle_count=1,
        tangle_ratio=0.2,
        max_depth=2,
        community_count=3,
    )


# --- sparkline ---------------------------------------------------------------


def test_sparkline_empty_is_empty_string():
    assert sparkline([]) == ""


def test_sparkline_single_value_is_one_glyph():
    out = sparkline([0.5])
    assert len(out) == 1
    assert out in "▁▂▃▄▅▆▇█"


def test_sparkline_constant_series_renders_flat():
    out = sparkline([0.5, 0.5, 0.5, 0.5])
    assert len(out) == 4
    assert len(set(out)) == 1


_SPARK_GLYPHS = "▁▂▃▄▅▆▇█"


def _glyph_indices(rendered: str) -> list[int]:
    return [_SPARK_GLYPHS.index(ch) for ch in rendered]


def test_sparkline_monotonic_increase_is_ascending():
    indices = _glyph_indices(sparkline([0.1, 0.3, 0.5, 0.7, 0.9]))
    assert indices == sorted(indices)
    assert indices[0] == 0
    assert indices[-1] == len(_SPARK_GLYPHS) - 1


def test_sparkline_monotonic_decrease_is_descending():
    indices = _glyph_indices(sparkline([0.9, 0.7, 0.5, 0.3, 0.1]))
    assert indices == sorted(indices, reverse=True)


# --- render_text -------------------------------------------------------------


def test_render_text_empty_history_explains_how_to_record():
    out = render_text([], last_n=10)
    assert "No archy score history" in out
    assert "--record" in out


def test_render_text_includes_table_columns_and_sparkline():
    rows = [
        _row(0.4, when="2026-05-08T10:00:00Z", commit="aaaaaaa"),
        _row(0.5, when="2026-05-09T10:00:00Z", commit="bbbbbbb"),
        _row(0.6, when="2026-05-10T10:00:00Z", commit="ccccccc"),
    ]
    out = render_text(rows, last_n=10)
    assert "0.400 -> 0.600" in out
    assert "aaaaaaa" in out
    assert "bbbbbbb" in out
    assert "ccccccc" in out
    for column in ["score", "mod", "acy", "dep", "eq"]:
        assert column in out
    # The rows carry UTC timestamps with the zone stripped; the header says so.
    assert "when (UTC)" in out
    assert "2026-05-10 10:00" in out


def test_render_text_truncates_to_last_n():
    rows = [_row(i / 10) for i in range(20)]
    out = render_text(rows, last_n=5)
    assert "last 5 of 20" in out


def test_render_text_handles_missing_commit():
    rows = [_row(0.5, commit=None)]
    out = render_text(rows, last_n=10)
    assert "?" in out


def test_trend_skips_infinity_nan_and_unreadable_rows_with_count(tmp_path: Path):
    hist_dir = tmp_path / ".archy"
    hist_dir.mkdir()
    good_row = {
        "timestamp": "2026-12-05T10:00:00Z",
        "commit": "abc1234",
        "branch": "main",
        "internal_only": True,
        "score": {
            "overall": 0.8,
            "modularity": 0.8,
            "acyclicity": 1.0,
            "depth": 0.7,
            "equality": 0.8,
            "complexity": 0.7,
        },
        "inputs": {
            "module_count": 5,
            "edge_count": 4,
            "cycle_count": 0,
            "tangle_ratio": 0.0,
            "max_depth": 2,
            "community_count": 1,
        },
    }
    inf_row = {**good_row, "score": {**good_row["score"], "overall": "Infinity"}}
    nan_row = {**good_row, "score": {**good_row["score"], "overall": "NaN"}}
    (hist_dir / "history.jsonl").write_text(
        "\n".join(
            [
                json.dumps(good_row),
                json.dumps(inf_row).replace('"Infinity"', "Infinity"),
                json.dumps(nan_row).replace('"NaN"', "NaN"),
                "{not valid json",
                json.dumps(good_row),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    text_res = CliRunner().invoke(main, ["trend", str(tmp_path)])
    assert text_res.exit_code == 0, text_res.output
    assert "last 2 of 2 records, 3 unreadable skipped" in text_res.stdout

    json_res = CliRunner().invoke(main, ["trend", str(tmp_path), "--format", "json"])
    assert json_res.exit_code == 0, json_res.output
    parsed = json.loads(json_res.stdout)
    assert len(parsed) == 2
    assert "3 unreadable record(s) skipped" in json_res.stderr


def test_trend_rejects_non_finite_complexity_boolean_and_overflow_and_reports_all_surfaces(
    tmp_path: Path,
):
    import pytest

    from archy.mcp_runs import run_score, run_trend

    pkg = tmp_path / "app"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "m.py").write_text("x = 1\n", encoding="utf-8")
    hist_dir = tmp_path / ".archy"
    hist_dir.mkdir()
    base = {
        "timestamp": "2026-12-05T10:00:00Z",
        "commit": "abc1234",
        "branch": "main",
        "internal_only": True,
        "score": {
            "overall": 0.8,
            "modularity": 0.8,
            "acyclicity": 1.0,
            "depth": 0.7,
            "equality": 0.8,
            "complexity": 0.7,
        },
        "inputs": {
            "module_count": 5,
            "edge_count": 4,
            "cycle_count": 0,
            "tangle_ratio": 0.0,
            "max_depth": 2,
            "community_count": 1,
        },
    }
    bad_complexity = {**base, "score": {**base["score"], "complexity": "NaN"}}
    bool_overall = {**base, "score": {**base["score"], "overall": True}}
    huge_line = json.dumps({**base, "score": {**base["score"], "overall": "__HUGE__"}}).replace(
        '"__HUGE__"', "1" + "0" * 400
    )
    (hist_dir / "history.jsonl").write_text(
        "\n".join(
            [
                json.dumps(bad_complexity).replace('"NaN"', "NaN"),
                json.dumps(bool_overall),
                huge_line,
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # CLI trend when all rows are unreadable
    cli_trend = CliRunner().invoke(main, ["trend", str(tmp_path)])
    assert cli_trend.exit_code == 0, cli_trend.output
    assert "No readable archy score history (3 unreadable record(s) skipped)" in cli_trend.stdout

    # render --view trend when all rows are unreadable
    render_res = CliRunner().invoke(main, ["render", str(tmp_path), "--view", "trend"])
    assert render_res.exit_code == 0, render_res.output
    assert "No readable archy score history (3 unreadable record(s) skipped)." in render_res.stdout

    # CLI score --strict and MCP run_score(strict=True)
    cli_strict = CliRunner().invoke(main, ["score", str(tmp_path), "--strict", "--format", "json"])
    assert cli_strict.exit_code == 0, cli_strict.output
    cli_gate = json.loads(cli_strict.stdout)["gate"]
    assert cli_gate["passed"] is True
    assert "3 unreadable record(s) skipped" in cli_gate["reason"]

    mcp_score = run_score(
        tmp_path, internal_only=True, record=False, strict=True, strict_tolerance=0.02
    )
    assert mcp_score.gate is not None
    assert "3 unreadable record(s) skipped" in mcp_score.gate.reason

    # MCP run_trend warns on skipped rows
    with pytest.warns(UserWarning, match="3 unreadable record\\(s\\) skipped"):
        assert run_trend(tmp_path, last_n=10).rows == ()
