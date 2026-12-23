"""Property tests for `.archy/history.jsonl`: round trip, damaged records, the gate, trend.

The oracle is the list of rows that was written, and integer arithmetic for the
gate. Damaged records are ones that cannot be a row by construction.
"""

from __future__ import annotations

import json
import tempfile
from collections import Counter
from pathlib import Path

import pytest
from click.testing import CliRunner

pytest.importorskip("hegel")

import hegel.generators as gs

from archy.cli import main
from archy.history import HistoryRow, append, read_with_skipped, score_gate
from tests.hegel_support import hegel_test

AXES = ("overall", "modularity", "acyclicity", "depth", "equality")
INPUTS = ("module_count", "edge_count", "cycle_count", "max_depth", "community_count")
SCOPES = (True, False, None)


@pytest.fixture(autouse=True)
def _quiet_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))


def _rows(tc) -> HistoryRow:
    text = gs.text(max_size=12)
    axis = gs.floats(0.0, 1.0)
    return HistoryRow(
        timestamp=tc.draw(text),
        commit=tc.draw(gs.one_of(gs.just(None), text)),
        branch=tc.draw(gs.one_of(gs.just(None), text)),
        internal_only=tc.draw(gs.sampled_from(SCOPES)),
        complexity=tc.draw(gs.one_of(gs.just(None), axis)),
        tangle_ratio=tc.draw(gs.floats(allow_nan=False, allow_infinity=False)),
        **{name: tc.draw(axis) for name in AXES},
        **{name: tc.draw(gs.integers(-5, 10**30)) for name in INPUTS},
    )


def _record(**changes: object) -> dict:
    record: dict = {
        "timestamp": "2026-01-01T00:00:00Z",
        "commit": "abc",
        "branch": "main",
        "internal_only": False,
        "score": dict.fromkeys((*AXES, "complexity"), 0.5),
        "inputs": dict.fromkeys((*INPUTS, "tangle_ratio"), 1),
    }
    for dotted, value in changes.items():
        outer, _, inner = dotted.partition("__")
        if not inner:
            record[outer] = value
        else:
            record[outer] = {**record[outer], inner: value}
    return record


def _torn(tc) -> bytes:
    whole = json.dumps(_record()).encode()
    return whole[: tc.draw(gs.integers(1, len(whole) - 1))]


def _not_utf8(tc) -> bytes:
    return b'{"timestamp": "\xff\xfe"}'


def _not_json(tc) -> bytes:
    return b"<<<<<<< HEAD"


def _not_object(tc) -> bytes:
    return tc.draw(gs.sampled_from((b"[]", b"3", b"null", b'"row"', b"{}")))


def _missing_field(tc) -> bytes:
    record = _record()
    outer = tc.draw(gs.sampled_from(("score", "inputs", "timestamp")))
    if outer == "timestamp":
        del record["timestamp"]
    else:
        names = AXES if outer == "score" else INPUTS
        del record[outer][tc.draw(gs.sampled_from(names))]
    return json.dumps(record).encode()


def _wrong_type(tc) -> bytes:
    field, value = tc.draw(
        gs.sampled_from(
            (
                ("score__overall", "0.5"),
                ("score__depth", None),
                ("score__equality", True),
                ("score__complexity", "high"),
                ("inputs__module_count", 1.5),
                ("inputs__tangle_ratio", float("nan")),
                ("inputs__max_depth", "3"),
                ("internal_only", 1),
                ("timestamp", 5),
                ("score", []),
            )
        )
    )
    return json.dumps(_record(**{field: value})).encode()


def _out_of_range(tc) -> bytes:
    field = tc.draw(gs.sampled_from([*AXES, "complexity"]))
    value = tc.draw(gs.sampled_from((-0.001, 1.001, float("inf"), 10**400)))
    return json.dumps(_record(**{f"score__{field}": value})).encode()


DAMAGE = {
    "torn": _torn,
    "utf8": _not_utf8,
    "not_json": _not_json,
    "not_object": _not_object,
    "missing": _missing_field,
    "value": _wrong_type,
    "range": _out_of_range,
}


def _damaged(tc) -> tuple[str, bytes]:
    """One line that is not a row: the kind of damage and the bytes."""
    kind = tc.draw(gs.sampled_from(tuple(DAMAGE)))
    return kind, DAMAGE[kind](tc)


def _assert_reached(seen: Counter[str], *shapes: str) -> None:
    for shape in shapes:
        assert seen[shape], (shape, seen)


def _write_damage(tc, path: Path, line: bytes) -> bool:
    """Append a damaged record; whether it was left without its newline."""
    torn_tail = tc.draw(gs.booleans())
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as fh:
        # A previous torn tail must be ended, or two damages share a line.
        if _unterminated(fh, path):
            fh.write(b"\n")
        fh.write(line if torn_tail else line + b"\r\n")
        if not torn_tail and tc.draw(gs.booleans()):
            fh.write(b"  \n")
    return torn_tail


def _unterminated(fh, path: Path) -> bool:
    return bool(fh.tell()) and not path.read_bytes().endswith(b"\n")


def _has_line_break(text: str) -> bool:
    return any(c in text for c in "\n\r\u2028")


def _check_round_trip(tc, seen: Counter[str], path: Path) -> None:
    written: list[HistoryRow] = []
    damaged = 0
    torn_tail = False
    for _ in range(tc.draw(gs.integers(1, 6))):
        if tc.draw(gs.booleans()):
            row = _rows(tc)
            append(path, row)
            written.append(row)
            seen["row_after_torn_tail"] += torn_tail
            seen["awkward_text"] += _has_line_break(row.timestamp)
            torn_tail = False
            continue
        kind, line = _damaged(tc)
        seen[kind] += 1
        damaged += 1
        torn_tail = _write_damage(tc, path, line)
    rows, skipped = read_with_skipped(path)
    assert rows == written
    assert skipped == damaged


def test_appended_rows_read_back_exactly_past_damaged_records() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=150)
    def run(tc) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _check_round_trip(tc, seen, Path(tmp) / "nested" / ".archy" / "history.jsonl")

    run()
    _assert_reached(seen, *DAMAGE, "row_after_torn_tail", "awkward_text")


def _draw_history(tc, path: Path) -> list[tuple[bool | None, int]]:
    """Write rows of (scope, score in hundredths)."""
    path.parent.mkdir()
    history = tc.draw(
        gs.lists(gs.tuples(gs.sampled_from(SCOPES), gs.integers(40, 60)), min_size=0, max_size=6)
    )
    for number, (scope, cents) in enumerate(history):
        record = _record(internal_only=scope, commit=str(number))
        record["score"]["overall"] = cents / 100
        with path.open("a") as fh:
            fh.write(json.dumps(record) + "\n")
    return history


def _rows_of_scope(history: list, scope: bool | None) -> list[tuple[int, int]]:
    return [(n, c) for n, (s, c) in enumerate(history) if s is scope]


def _assert_no_baseline(seen: Counter[str], got: dict, history: list, record_flag: bool) -> None:
    seen["no_baseline_refused" if history and not record_flag else "seeded"] += 1
    assert got["previous"] is None
    assert got["passed"] is (record_flag or not history)


def _check_gate(tc, seen: Counter[str], path: Path) -> None:
    history = _draw_history(tc, path)
    internal = tc.draw(gs.booleans())
    tolerance = tc.draw(gs.integers(0, 5))
    record_flag = tc.draw(gs.booleans())
    same = _rows_of_scope(history, internal)
    baseline = (same or _rows_of_scope(history, None) or [None])[-1]
    # Near the baseline, so both verdicts and the exact boundary are drawn.
    around = 50 if baseline is None else baseline[1]
    current = around + tc.draw(gs.integers(-7, 2))

    got = score_gate(
        path, current / 100, tolerance / 100, internal_only=internal, record=record_flag
    )
    if baseline is None:
        _assert_no_baseline(seen, got, history, record_flag)
        return
    number, previous = baseline
    seen["legacy" if not same else "scoped"] += 1
    seen["exact_boundary"] += previous - current == tolerance and tolerance > 0
    seen["failed" if current - previous < -tolerance else "passed"] += 1
    assert got["previous_commit"] == str(number)
    assert got["previous"] == previous / 100
    assert got["passed"] is (current - previous >= -tolerance)


def test_the_gate_compares_against_the_newest_row_of_the_scope() -> None:
    """Scores are whole hundredths, so the expected verdict is integer arithmetic."""
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=150)
    def run(tc) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _check_gate(tc, seen, Path(tmp) / ".archy" / "history.jsonl")

    run()
    _assert_reached(
        seen,
        "no_baseline_refused",
        "seeded",
        "legacy",
        "scoped",
        "exact_boundary",
        "failed",
        "passed",
    )


def _check_trend(tc, seen: Counter[str], root: str) -> None:
    path = Path(root) / ".archy" / "history.jsonl"
    rows = [_rows(tc) for _ in range(tc.draw(gs.integers(1, 4)))]
    for row in rows:
        append(path, row)
    last = tc.draw(gs.integers(1, 5))
    result = CliRunner().invoke(main, ["trend", root, "--last", str(last), "--format=json"])
    assert result.exit_code == 0, result.output
    expected = rows[max(0, len(rows) - last) :]
    seen["cut" if len(rows) > last else "all"] += 1
    _assert_shown(json.loads(result.stdout), expected)


def _assert_shown(shown: list[dict], expected: list[HistoryRow]) -> None:
    assert [r["timestamp"] for r in shown] == [r.timestamp for r in expected]
    assert [r["score"]["overall"] for r in shown] == [r.overall for r in expected]
    assert [r["internal_only"] for r in shown] == [r.internal_only for r in expected]


def test_trend_shows_the_last_n_rows_in_order() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=40)
    def run(tc) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _check_trend(tc, seen, tmp)

    run()
    assert seen["cut"] and seen["all"], seen


# Found by these properties, not fixed here. `read_with_skipped` catches only
# UnicodeDecodeError and JSONDecodeError around `json.loads`, so a line that makes
# the parser raise anything else aborts the read instead of being skipped.
@pytest.mark.xfail(strict=True, raises=(ValueError, RecursionError), reason="bug #1747: reader")
@pytest.mark.parametrize(
    "line",
    [
        pytest.param('{"n": ' + "1" * 5000 + "}", id="integer-past-the-str-digit-limit"),
        pytest.param("[" * 200_000, id="nesting-past-the-recursion-limit"),
    ],
)
def test_a_line_the_json_parser_rejects_outright_is_skipped(tmp_path: Path, line: str) -> None:
    path = tmp_path / "history.jsonl"
    path.write_text(line + "\n")
    assert read_with_skipped(path) == ([], 1)
