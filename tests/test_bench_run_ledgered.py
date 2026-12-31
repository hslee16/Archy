"""The loop a pre-registered scan runs its units through (#2128): one ledger row
a unit, errors retried, and a stop when the tool under measurement changes."""

from __future__ import annotations

import importlib
import json

import pytest

from tests.affected_recall_helpers import IDENTITY, ledger_rows

supervise = importlib.import_module("_supervise")
Ledger, run_ledgered = supervise.Ledger, supervise.run_ledgered

UNITS = [{"name": "a"}, {"name": "b"}, {"name": "c"}]


def _run(ledger, measure, identity=lambda: IDENTITY) -> None:
    run_ledgered(UNITS, ledger, key=lambda unit: unit["name"], measure=measure, identity=identity)


def _row(unit: dict, identity: dict) -> dict:
    return {"archy": identity, "seen": unit["name"]}


def test_every_unit_gets_a_row_that_carries_the_identity_it_was_measured_with(tmp_path):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    _run(ledger, _row)
    assert ledger_rows(ledger.path) == [("a", "ok"), ("b", "ok"), ("c", "ok")]
    assert ledger.get("b") == {"key": "b", "status": "ok", "archy": IDENTITY, "seen": "b"}


def test_a_unit_with_a_row_is_not_measured_again(tmp_path):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.record("b", _row({"name": "b"}, IDENTITY))
    seen = []
    _run(ledger, lambda unit, identity: seen.append(unit["name"]) or _row(unit, identity))
    assert seen == ["a", "c"]


def test_a_unit_that_raises_is_recorded_as_an_error_and_the_rest_still_run(tmp_path, capsys):
    """`b` raises: the loop goes on to `c`, exits 1, and the next run measures only
    `b` again."""
    ledger = Ledger(tmp_path / "ledger.jsonl")

    def measure(unit, identity):
        if unit["name"] == "b":
            raise RuntimeError("boom")
        return _row(unit, identity)

    with pytest.raises(SystemExit) as stopped:
        _run(ledger, measure)
    assert stopped.value.code == 1
    assert ledger_rows(ledger.path) == [("a", "ok"), ("b", "error"), ("c", "ok")]
    assert "1 units left with an error" in capsys.readouterr().err

    again = Ledger(ledger.path)
    seen = []
    _run(again, lambda unit, identity: seen.append(unit["name"]) or _row(unit, identity))
    assert seen == ["b"]


def test_a_tool_that_changes_under_a_unit_stops_the_run_and_records_nothing_for_it(tmp_path):
    """The identity is read at the start and after every unit. It changes while `b`
    is measured, so `a` has a row and `b` and `c` have none."""
    ledger = Ledger(tmp_path / "ledger.jsonl")
    answers = iter([IDENTITY, IDENTITY, {**IDENTITY, "commit": "def"}])
    with pytest.raises(SystemExit, match="archy changed under the run at b"):
        _run(ledger, _row, identity=lambda: next(answers))
    assert ledger_rows(ledger.path) == [("a", "ok")]


def test_a_row_written_by_another_tool_stops_the_run_before_anything_is_measured(tmp_path):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.record("a", _row({"name": "a"}, {**IDENTITY, "commit": "old"}))
    seen = []
    with pytest.raises(SystemExit, match="a was measured with another archy"):
        _run(ledger, lambda unit, identity: seen.append(unit) or _row(unit, identity))
    assert seen == []


def test_an_interrupt_exits_130_keeps_what_was_written_and_says_how_to_resume(tmp_path, capsys):
    ledger = Ledger(tmp_path / "ledger.jsonl")

    def measure(unit, identity):
        if unit["name"] == "b":
            raise KeyboardInterrupt
        return _row(unit, identity)

    with pytest.raises(SystemExit) as stopped:
        _run(ledger, measure)
    assert stopped.value.code == 130
    assert ledger_rows(ledger.path) == [("a", "ok")]
    assert "run the same command again to resume" in capsys.readouterr().err


def test_a_row_that_is_no_result_is_kept_as_an_error_row_and_measured_again(tmp_path, capsys):
    """`b`'s measure raises `NoResult` with its row: the row is written whole with
    status "error", the run exits 1, and the next run measures `b` alone."""
    ledger = Ledger(tmp_path / "ledger.jsonl")

    def measure(unit, identity):
        row = {**_row(unit, identity), "failed": unit["name"] == "b"}
        if row["failed"]:
            raise supervise.NoResult(row)
        return row

    with pytest.raises(SystemExit) as stopped:
        _run(ledger, measure)
    assert stopped.value.code == 1
    assert ledger_rows(ledger.path) == [("a", "ok"), ("b", "error"), ("c", "ok")]
    kept = [json.loads(line) for line in ledger.path.read_text().splitlines()][1]
    assert kept == {"key": "b", "status": "error", "archy": IDENTITY, "seen": "b", "failed": True}
    assert "1 units left with an error" in capsys.readouterr().err

    seen = []
    _run(
        Ledger(ledger.path),
        lambda unit, identity: seen.append(unit["name"]) or _row(unit, identity),
    )
    assert seen == ["b"]


def test_a_study_with_more_than_one_ledger_says_where_each_row_goes(tmp_path):
    """`a` and `c` belong in one ledger and `b` in another; a row already in `b`'s
    is found there, and the opening look is inside the run like the rest."""
    odd, even = Ledger(tmp_path / "odd.jsonl"), Ledger(tmp_path / "even.jsonl")
    even.record("b", _row({"name": "b"}, IDENTITY))
    seen = []
    run_ledgered(
        UNITS,
        lambda unit: even if unit["name"] == "b" else odd,
        key=lambda unit: unit["name"],
        measure=lambda unit, identity: seen.append(unit["name"]) or _row(unit, identity),
        identity=lambda: IDENTITY,
    )
    assert seen == ["a", "c"]
    assert ledger_rows(odd.path) == [("a", "ok"), ("c", "ok")]
    assert ledger_rows(even.path) == [("b", "ok")]


def test_an_interrupt_of_the_look_that_opens_the_run_exits_130(tmp_path, capsys):
    def identity():
        raise KeyboardInterrupt

    with pytest.raises(SystemExit) as stopped:
        _run(Ledger(tmp_path / "ledger.jsonl"), _row, identity)
    assert stopped.value.code == 130
    assert "run the same command again to resume" in capsys.readouterr().err
