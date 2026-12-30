"""The runner of the facade study (#1164): selection, the fixed verdict rule, the ledger.

Expected values are worked by hand. Nothing here clones a project, and one test alone
asks git a question (which commit HEAD is).
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import networkx as nx
import pytest

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import facade_depth as fd  # ty: ignore[unresolved-import]  (added to sys.path above)
from facade_split import PLAIN_EDGE  # ty: ignore[unresolved-import]


def module_source(definitions: int, lines: int) -> str:
    """`definitions` one-line functions, padded with assignments to dunder names
    (code lines that are not definitions) up to `lines` code lines."""
    body = [f"def f{i}(): return {i}" for i in range(definitions)]
    padding = [f"__pad{i}__ = {i}" for i in range(lines - definitions)]
    return "\n".join(body + padding) + "\n"


def cell(a: float, b: float, axis: str = "depth") -> dict:
    return {"A": {axis: a}, "B": {axis: b}}


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("pkg/tests/helpers.py", True),
        ("pkg/test/util.py", True),
        ("pkg/testing/plugin.py", True),
        ("pkg/test_core.py", True),
        ("pkg/core_test.py", True),
        ("pkg/conftest.py", True),
        ("pkg/core.py", False),
        ("pkg/contest.py", False),
        ("pkg/latest/core.py", False),
    ],
)
def test_which_files_are_test_files(path, expected):
    assert fd.is_test_file(Path(path)) is expected


def test_eligible_takes_large_modules_largest_first_and_leaves_out_the_rest(tmp_path):
    """Eligible: 8 or more definitions and 300 or more code lines, not a package
    init, not a test file, readable. `b` and `a` tie on lines and sort by name."""
    files = {
        "big": module_source(10, 400),
        "b": module_source(8, 300),
        "a": module_source(8, 300),
        "few_defs": module_source(7, 400),
        "short": module_source(20, 299),
        "pkg_init": module_source(10, 400),
        "test_big": module_source(10, 400),
        "broken": "def (:\n" * 400,
    }
    graph = nx.DiGraph()
    for name, source in files.items():
        path = tmp_path / f"{name}.py"
        path.write_text(source)
        graph.add_node(name, path=str(path), is_package=name == "pkg_init")
    graph.add_node("no_path", path=None, is_package=False)
    graph.add_node("missing", path=str(tmp_path / "missing.py"), is_package=False)

    assert fd.eligible(graph) == [("big", 400, 10), ("a", 300, 8), ("b", 300, 8)]


def test_on_longest_path_counts_a_cycle_as_one_step():
    """top, mid, low, leaf is the longest chain (3 links). side hangs off top and
    ends there (1 link). loop_a and loop_b import each other and sit between mid and
    leaf, beside low, so they are one step of a chain as long as the longest one."""
    graph = nx.DiGraph(
        [
            ("top", "mid"),
            ("mid", "low"),
            ("low", "leaf"),
            ("top", "side"),
            ("mid", "loop_a"),
            ("loop_a", "loop_b"),
            ("loop_b", "loop_a"),
            ("loop_b", "leaf"),
        ]
    )
    assert [n for n in sorted(graph) if fd.on_longest_path(graph, n)] == [
        "leaf",
        "loop_a",
        "loop_b",
        "low",
        "mid",
        "top",
    ]
    assert not fd.on_longest_path(graph, "side")


def test_verdict_is_a_defect_only_when_all_three_conditions_hold():
    """20 projects. In 11, the facade arm drops 0.05 and the other arm 0.0; in 9
    neither moves. A is down in 11 of 20 (a majority), B is still in 20 of 20, and
    the median gap is -0.05 (the 10th and 11th of the sorted gaps are both -0.05)."""
    cells = [cell(-0.05, 0.0)] * 11 + [cell(0.0, 0.0)] * 9
    result = fd.verdict(cells, "depth")
    assert (result["n"], result["A_down"], result["B_still"]) == (20, 11, 20)
    assert result["median_gap"] == pytest.approx(-0.05)
    assert result["reading"] == "metric defect"


def test_exactly_half_is_not_a_majority():
    cells = [cell(-0.05, 0.0)] * 10 + [cell(0.0, 0.0)] * 10
    result = fd.verdict(cells, "depth")
    assert result["conditions"]["A_moves_down_in_a_majority"] is False
    assert result["reading"] == "not a defect"


def test_a_move_of_exactly_the_tolerance_is_not_a_move():
    """A at -0.02 has not moved down; B at +-0.02 has not moved."""
    cells = [cell(-0.02, 0.02)] * 12 + [cell(-0.02, -0.02)] * 8
    result = fd.verdict(cells, "depth")
    assert (result["A_down"], result["B_still"]) == (0, 20)


def test_a_majority_can_move_while_the_median_gap_stays_inside_the_tolerance():
    """A drops 0.03 and B 0.015 in every project: both majorities hold, and the gap
    is only -0.015, so the third condition fails."""
    result = fd.verdict([cell(-0.03, -0.015)] * 20, "depth")
    assert result["conditions"] == {
        "A_moves_down_in_a_majority": True,
        "B_does_not_move_in_a_majority": True,
        "median_gap_below_minus_tolerance": False,
    }
    assert result["reading"] == "not a defect"


def test_when_both_arms_move_the_split_is_what_costs():
    """Both arms drop 0.05 in 15 of 20: the facade is not what is responsible. B
    rising by 0.05 is a move too."""
    down = fd.verdict([cell(-0.05, -0.05)] * 15 + [cell(0.0, 0.0)] * 5, "depth")
    assert down["reading"] == "the split itself costs, not the facade"
    up = fd.verdict([cell(-0.05, 0.05)] * 15 + [cell(0.0, 0.0)] * 5, "depth")
    assert up["B_still"] == 5
    assert up["reading"] == "the split itself costs, not the facade"


def test_fewer_than_twenty_projects_is_inconclusive_whatever_they_say():
    result = fd.verdict([cell(-0.05, 0.0)] * 19, "depth")
    assert all(result["conditions"].values())
    assert result["reading"] == "inconclusive"


def test_verdict_reads_the_axis_it_is_asked_for():
    cells = [{"A": {"depth": -0.05, "modularity": 0.0}, "B": {"depth": 0.0, "modularity": 0.0}}]
    assert fd.verdict(cells * 20, "depth")["reading"] == "metric defect"
    assert fd.verdict(cells * 20, "modularity")["reading"] == "not a defect"


def test_report_groups_cells_and_lists_what_was_dropped():
    def split(on_path: bool) -> dict:
        flat = {"depth": 0.0, "modularity": 0.0}
        return {"module": "m", "on_longest_path": on_path, "A": dict(flat), "B": dict(flat)}

    rows = [
        {"name": "one", "primary": split(True), "second": split(False), "triple": None},
        {"name": "two", "primary": split(False), "second": None, "triple": split(False)},
        {"name": "three", "dropped": "2 eligible modules, fewer than 3"},
    ]
    result = fd.report(rows)
    assert result["dropped"] == {"three": "2 eligible modules, fewer than 3"}
    for axis in ("depth", "modularity"):
        counts = {name: v[axis]["n"] for name, v in result["verdicts"].items()}
        assert counts == {"primary": 2, "primary_on_longest_path": 1, "second": 1, "triple": 1}


def test_run_skips_what_is_done_retries_what_failed_and_survives_a_crash(monkeypatch, tmp_path):
    """Ledger before: `done` ok, `failed` error. Corpus: done, failed, crashes, fresh.
    `done` is not run again. `crashes` raises inside its unit; the batch goes on and
    records it. Each unit adds exactly one whole line."""
    ledger = tmp_path / "state" / "ledger.jsonl"
    monkeypatch.setattr(fd, "STATE", tmp_path / "state")
    monkeypatch.setattr(fd, "LEDGER", ledger)
    monkeypatch.setattr(
        fd, "corpus", lambda: [{"name": n} for n in ("done", "failed", "crashes", "fresh")]
    )
    (tmp_path / "state").mkdir()
    ledger.write_text(
        json.dumps({"key": "done", "name": "done", "status": "ok"})
        + "\n"
        + json.dumps({"key": "failed", "name": "failed", "status": "error", "error": "earlier"})
        + "\n"
    )
    ran = []

    def fake_unit(name: str, flight) -> dict:
        ran.append(name)
        if name == "crashes":
            raise RuntimeError("scorer blew up")
        return {"name": name, "status": "ok"}

    monkeypatch.setattr(fd, "_run_unit", fake_unit)
    fd.run(workers=1)

    assert ran == ["failed", "crashes", "fresh"]
    lines = ledger.read_text().splitlines()
    assert ledger.read_text().endswith("\n") and len(lines) == 5
    added = [json.loads(line) for line in lines[2:]]
    assert [(r["key"], r["name"], r["status"]) for r in added] == [
        ("failed", "failed", "ok"),
        ("crashes", "crashes", "error"),
        ("fresh", "fresh", "ok"),
    ]
    assert "scorer blew up" in added[1]["error"]


def test_run_resumes_from_a_ledger_whose_last_line_was_torn(monkeypatch, tmp_path, capsys):
    """Ledger before: `a` ok, then half a row for `b` with no newline (a hard kill).
    `a` is not run again and `b` is. The new row for `b` lands on a line of its own,
    so the report reads both projects, in corpus order."""
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(fd, "STATE", tmp_path)
    monkeypatch.setattr(fd, "LEDGER", ledger)
    monkeypatch.setattr(fd, "corpus", lambda: [{"name": "b"}, {"name": "a"}])
    whole = json.dumps({"key": "a", "name": "a", "status": "ok", "dropped": "too few"})
    ledger.write_text(whole + "\n" + '{"key": "b", "name": "b", "status": "ok", "dro')
    ran = []

    def fake_unit(name: str, flight) -> dict:
        ran.append(name)
        return {"name": name, "status": "ok", "dropped": "none eligible"}

    monkeypatch.setattr(fd, "_run_unit", fake_unit)
    fd.run(workers=1)

    assert ran == ["b"]
    last = json.loads(ledger.read_text().splitlines()[-1])
    assert (last["key"], last["dropped"]) == ("b", "none eligible")
    capsys.readouterr()
    fd._report_stage()
    shown = json.loads(capsys.readouterr().out)
    assert [row["name"] for row in shown["projects"]] == ["b", "a"]
    assert shown["dropped"] == {"b": "none eligible", "a": "too few"}


def test_an_interrupt_ends_the_units_in_flight_and_records_none_of_them(monkeypatch, tmp_path):
    """Two units, two workers. `held` starts a real child in its own session, as a
    unit does, and waits for it; `struck` raises the interrupt once `held` is waiting.
    The run exits 130, the child is dead (killed by SIGKILL, so the wait returns -9
    well inside its 60 seconds), and the ledger holds no row for either."""
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(fd, "STATE", tmp_path)
    monkeypatch.setattr(fd, "LEDGER", ledger)
    monkeypatch.setattr(fd, "corpus", lambda: [{"name": "struck"}, {"name": "held"}])
    waiting = threading.Event()
    ended = []

    def fake_unit(name: str, flight) -> dict:
        if name == "struck":
            assert waiting.wait(10)
            raise KeyboardInterrupt
        child = subprocess.Popen(["sleep", "60"], start_new_session=True)
        flight.add(child.pid)
        waiting.set()
        ended.append(child.wait(timeout=30))
        return {"name": name, "status": "error", "error": "killed"}

    monkeypatch.setattr(fd, "_run_unit", fake_unit)
    with pytest.raises(SystemExit) as stopped:
        fd.run(workers=2)

    assert stopped.value.code == 130
    assert ended == [-9]
    assert not ledger.exists()


def test_a_unit_that_starts_after_the_stop_is_ended_at_once():
    flight = fd._InFlight()
    flight.stop()
    child = subprocess.Popen(["sleep", "60"], start_new_session=True)
    flight.add(child.pid)
    assert child.wait(timeout=30) == -9


def test_a_unit_that_finished_is_not_killed_by_a_later_stop():
    """Its process group number may belong to something else by then."""
    flight = fd._InFlight()
    child = subprocess.Popen(["sleep", "60"], start_new_session=True)
    flight.add(child.pid)
    flight.discard(child.pid)
    flight.stop()
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            child.wait(timeout=0.5)
    finally:
        child.kill()
        child.wait()


def test_a_unit_that_fails_is_an_error_row_carrying_the_last_line_it_printed():
    """No project has this name, so the child process dies looking it up."""
    flight = fd._InFlight()
    row = fd._run_unit("no-such-project", flight)
    assert (row["name"], row["status"]) == ("no-such-project", "error")
    assert "StopIteration" in row["error"]
    assert flight._groups == set()


def test_a_unit_that_outlasts_its_time_is_killed_and_is_a_stalled_row(monkeypatch, tmp_path):
    """The child here sleeps for 20 seconds whatever it is asked. Left alive it would
    hold `_run_unit` for all 20, so returning inside 10 shows it was killed."""
    sleeper = tmp_path / "sleeper"
    sleeper.write_text("#!/bin/sh\nexec sleep 20\n")
    sleeper.chmod(0o755)
    monkeypatch.setattr(fd.sys, "executable", str(sleeper))
    monkeypatch.setattr(fd, "UNIT_SECONDS", 0)
    flight = fd._InFlight()
    started = time.monotonic()
    row = fd._run_unit("any", flight)
    assert time.monotonic() - started < 10
    assert (row["name"], row["status"]) == ("any", "stalled")
    assert flight._groups == set()


def test_measure_drops_a_project_with_too_few_eligible_modules(monkeypatch):
    graph = nx.DiGraph([("a", "b")])
    monkeypatch.setattr(fd, "eligible", lambda g: [("a", 400, 9), ("b", 300, 8)])
    row = fd.measure(graph)
    assert row["dropped"] == "2 eligible modules, fewer than 3"
    assert "primary" not in row


def test_measure_splits_real_files_and_reports_every_cell(tmp_path):
    """Four eligible modules in a chain app, m1, m2, m3, leaf (4 links), each
    importing `f0` from the next for its own `f1`. The largest, m1, is on that chain.

    No `f` names another, so no split is refused, and `f0` and `f1` are both in a
    module's first half. With the facade the chain gains a level (5 links); without
    it the chain stays at 4. Depth is 1 / (1 + links / 8): 8/12 before, 8/13 with
    the facade. Splitting three of them adds three levels with facades (7) and none
    without.
    """
    sizes = {"m1": 500, "m2": 400, "m3": 350, "leaf": 300}
    order = ["m1", "m2", "m3", "leaf"]
    graph = nx.DiGraph()
    graph.add_node("app", path=None, is_package=False)
    for index, name in enumerate(order):
        target = order[index + 1] if index + 1 < len(order) else None
        head = f"from {target} import f0 as following\n" if target else "import os\n"
        body = module_source(8, sizes[name] - 1)
        source = head + body.replace("def f1(): return 1", "def f1(): return following")
        path = tmp_path / f"{name}.py"
        path.write_text(source)
        graph.add_node(name, path=str(path), is_package=False, function_count=8, cc_sum=8)
        if target:
            graph.add_edge(name, target, **{**PLAIN_EDGE, "lines": (1,), "names": ["f0"]})
    graph.add_edge("app", "m1", **{**PLAIN_EDGE, "lines": (1,), "names": ["f0"]})

    row = fd.measure(graph)

    assert row["eligible"] == 4 and row["refused"] == []
    primary = row["primary"]
    assert (primary["module"], primary["code_lines"], primary["on_longest_path"]) == (
        "m1",
        500,
        True,
    )
    assert row["base"]["max_depth"] == 4
    assert primary["A"]["max_depth"] == 5 and primary["B"]["max_depth"] == 4
    assert primary["A"]["depth"] == pytest.approx(8 / 13 - 8 / 12)
    assert primary["B"]["depth"] == pytest.approx(0.0)
    assert row["second"]["module"] == "m2"
    assert row["triple"]["modules"] == ["m1", "m2", "m3"]
    assert row["triple"]["A"]["max_depth"] == 7 and row["triple"]["B"]["max_depth"] == 4


def test_homes_map_a_name_only_when_one_changed_module_defines_it(monkeypatch):
    """`only` is defined in one module, `twice` in two: an ambiguous name is left
    out, so the replay leaves that definition where it was."""
    changed = {
        "archy.new": "def only(): pass\ndef twice(): pass\n",
        "archy.old": "def twice(): pass\n",
    }
    monkeypatch.setattr(fd, "_changed_modules", lambda commit: changed)
    assert fd._homes("abc") == {"only": "archy.new"}


def test_changed_modules_are_the_added_and_modified_python_files_under_src_archy(monkeypatch):
    status = (
        "M\tsrc/archy/old.py\nA\tsrc/archy/install/new.py\nD\tsrc/archy/dead.py\n"
        "A\tdocs/other.py\nA\tsrc/archy/notes.md\n"
    )

    def fake_git(*args: str) -> str:
        return status if args[0] == "diff-tree" else f"shown {args[1]}"

    monkeypatch.setattr(fd, "_git", fake_git)
    assert fd._changed_modules("abc") == {
        "archy.old": "shown abc:src/archy/old.py",
        "archy.install.new": "shown abc:src/archy/install/new.py",
    }


def test_git_answers_about_this_repository_whatever_git_dir_says_and_raises_on_failure(
    monkeypatch, tmp_path
):
    """`GIT_DIR` pointing at an empty directory would make every command fail if it
    were inherited. HEAD still resolves to a 40-character commit, and a ref that does
    not exist raises and is not read as an empty answer."""
    monkeypatch.setenv("GIT_DIR", str(tmp_path))
    assert len(fd._git("rev-parse", "HEAD").strip()) == 40
    with pytest.raises(subprocess.CalledProcessError):
        fd._git("rev-parse", "--verify", "--quiet", "no-such-ref-anywhere")
