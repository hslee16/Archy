"""The harness of the `affected` recall study (#1177): reading the dataset, judging a
selection, the fixed verdict rule, the ledger.

Expected values are worked by hand. Nothing here clones a project, reads the real
dataset or runs `archy affected`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import affected_recall as ar  # ty: ignore[unresolved-import]  (added to sys.path above)


def write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows))


@pytest.fixture
def dataset(monkeypatch, tmp_path):
    """Two projects. `one` has three ground-truth commits, of which EkstaP sampled
    two: c1 (truth a; EkstaP chose a and b of 4 test files) and c2 (no truth, nothing
    chosen, 4 test files). `two` has one: d1 (truth x and y; EkstaP chose only x of 2)."""
    monkeypatch.setattr(ar, "DATASET", tmp_path)
    monkeypatch.setattr(
        ar,
        "PROJECTS",
        {"one": ("o/one", "gt_one.json", "E_ONE.json"), "two": ("o/two", "gt_two.json", "E2.json")},
    )

    def truth(current: str, tests: list[str], total: int) -> dict:
        return {
            "current": current,
            "true_parent": f"{current}-parent",
            "tests_to_run": tests,
            "total_tests": total,
        }

    def chosen(current: str, tests: list[str]) -> dict:
        return {"current": current, "true_parent": f"{current}-parent", "tests_to_run": tests}

    write(
        tmp_path / "ground truth" / "gt_one.json",
        [truth("c1", ["a"], 4), truth("c2", [], 4), truth("unsampled", ["a", "b"], 4)],
    )
    write(tmp_path / "results/rq1/ekstap/E_ONE.json", [chosen("c1", ["b", "a"]), chosen("c2", [])])
    write(tmp_path / "ground truth" / "gt_two.json", [truth("d1", ["y", "x"], 2)])
    write(tmp_path / "results/rq1/ekstap/E2.json", [chosen("d1", ["x"])])


def test_units_are_the_commits_ekstap_sampled_each_with_its_truth(dataset):
    assert ar.units("one") == [
        {
            "project": "one",
            "current": "c1",
            "true_parent": "c1-parent",
            "truth": ["a"],
            "total_tests": 4,
            "reference": ["a", "b"],
        },
        {
            "project": "one",
            "current": "c2",
            "true_parent": "c2-parent",
            "truth": [],
            "total_tests": 4,
            "reference": [],
        },
    ]
    assert ar.key(ar.units("two")[0]) == "two@d1"


def test_reference_table_is_worked_from_the_files(dataset):
    """3 commits, 1 with no truth. EkstaP is safe on c1 and c2 and misses y on d1: 2.
    Skipped: `one` chose 2 of 8 test files (0.75), `two` 1 of 2 (0.5); the mean of the
    two projects is 0.625, where pooling the commits would give 1 - 3/10 = 0.7."""
    assert ar.reference_table() == {"commits": 3, "empty": 1, "safe": 2, "mean_skipped": 0.625}


def test_a_selection_is_safe_when_it_holds_the_whole_truth_set():
    assert ar.is_safe(["a", "b"], ["b", "c", "a"])
    assert not ar.is_safe(["a", "b"], ["a", "c"])
    assert ar.is_safe([], [])


def test_skipped_counts_only_files_the_dataset_knows_as_tests():
    """Selected: a and a helper. The dataset's tests: a, b, c, d. 1 of 4 chosen."""
    assert ar.skipped(["a", "tests/helper.py"], {"a", "b", "c", "d"}, 4) == 0.75


def test_universe_is_every_test_file_named_in_a_truth_set_or_a_reference_selection(dataset):
    assert ar.universe(ar.units("one")) == {"a", "b"}
    assert ar.universe(ar.units("two")) == {"x", "y"}


def test_relative_paths_are_posix_sorted_and_under_the_checkout(tmp_path):
    printed = f"{tmp_path}/tests/test_b.py\n\n{tmp_path}/pkg/tests/test_a.py\n"
    assert ar._relative(printed, tmp_path) == ["pkg/tests/test_a.py", "tests/test_b.py"]


def answer(code: int, out: str = "", err: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["archy"], code, out, err)


def test_select_asks_quietly_since_the_parent_and_limits_depth_only_when_told(
    monkeypatch, tmp_path
):
    asked = []

    def fake(*args: str) -> subprocess.CompletedProcess[str]:
        asked.append(args)
        return answer(0, f"{tmp_path}/tests/test_a.py\n", "one\ntwo\nthree\nfour\nfive\nsix\n")

    monkeypatch.setattr(ar, "_archy", fake)
    unbounded = ar.select(tmp_path, "abc", None)
    ar.select(tmp_path, "abc", 5)

    assert asked[0] == ("affected", str(tmp_path), "--since", "abc", "--quiet")
    assert asked[1] == (*asked[0], "--depth", "5")
    assert unbounded == {
        "exit": 0,
        "selected": ["tests/test_a.py"],
        "said": ["one"],
        "notes": ["two", "three", "four", "five", "six"],
    }


def test_diagnose_keeps_the_named_fields_and_only_the_exit_code_of_a_refusal(monkeypatch, tmp_path):
    payload = dict.fromkeys(ar.DIAGNOSTICS, False) | {"changed": ["a", "b"], "other": 1}
    monkeypatch.setattr(ar, "_archy", lambda *args: answer(0, json.dumps(payload)))
    assert ar.diagnose(tmp_path, "abc") == {
        "exit": 0,
        "changed": 2,
        **dict.fromkeys(ar.DIAGNOSTICS, False),
    }
    monkeypatch.setattr(ar, "_archy", lambda *args: answer(2, "", "Error: no"))
    assert ar.diagnose(tmp_path, "abc") == {"exit": 2}


def test_measure_runs_every_arm_on_a_checkout_of_the_commit(monkeypatch, tmp_path):
    seen = []

    @contextmanager
    def fake_worktree(clone: Path, ref: str):
        seen.append((clone, ref))
        yield tmp_path

    monkeypatch.setattr(ar, "worktree_at", fake_worktree)
    monkeypatch.setattr(ar, "select", lambda tree, since, depth: {"since": since, "depth": depth})
    monkeypatch.setattr(ar, "diagnose", lambda tree, since: {"since": since})
    unit = {"project": "one", "current": "c1", "true_parent": "p1", "truth": []}

    row = ar.measure(unit)

    assert seen == [(ar.clone_of("one"), "c1")]
    assert row["arms"] == {
        "unbounded": {"since": "p1", "depth": None},
        "depth5": {"since": "p1", "depth": 5},
    }
    assert row["diagnostics"] == {"since": "p1"} and row["current"] == "c1"


def arm(selected: list[str], code: int = 0, said: str = "") -> dict:
    return {"exit": code, "selected": selected, "said": [said] if said else [], "notes": []}


def row(current: str, truth: list[str], *arms: dict, **extra) -> dict:
    """A ledger row; `arms` are the unbounded arm and then the depth 5 arm."""
    unbounded, depth5 = arms
    return {
        "project": extra.get("project", "one"),
        "current": current,
        "true_parent": f"{current}-parent",
        "truth": truth,
        "total_tests": extra.get("total", 4),
        "reference": extra.get("reference", ["a", "b", "c", "d"]),
        "arms": {"unbounded": unbounded, "depth5": depth5},
        "diagnostics": {"run_all": extra.get("run_all", False)},
    }


REFUSED = arm([], 2, "Error: 5 module names map to more than one file")


@pytest.mark.parametrize(
    ("unbounded", "depth5", "expected"),
    [
        (arm(["a"]), arm([]), "selection"),
        (REFUSED, REFUSED, "refusal"),
        (arm([], 2, "Usage: archy affected [OPTIONS]"), REFUSED, "failure"),
        (arm(["a"]), REFUSED, "failure"),
        (arm([], 1, "Traceback"), arm([], 1, "Traceback"), "failure"),
    ],
)
def test_outcome_tells_a_selection_from_a_refusal_from_a_failure(unbounded, depth5, expected):
    assert ar.outcome(row("c", [], unbounded, depth5)) == expected


@pytest.mark.parametrize(
    ("rate", "answered", "judged", "expected"),
    [
        (1.0, 0.9499, 449, "inconclusive: too few commits answered"),
        (1.0, 0.95, 299, "inconclusive: too few selections to judge"),
        (0.99, 0.95, 300, "agrees with the reference"),
        (0.9899, 1.0, 449, "graph defects: safe on fewer commits than the reference"),
        (0.95, 1.0, 449, "graph defects: safe on fewer commits than the reference"),
        (0.9499, 1.0, 449, "not safe as a selector"),
    ],
)
def test_the_reading_follows_the_fixed_bars(rate, answered, judged, expected):
    assert ar._reading(rate, answered, judged) == expected


def test_report_judges_selections_and_counts_refusals_and_failures(monkeypatch):
    """Project `one`, a sample of 6, 5 recorded:

    - s1: truth a, b. Unbounded selects a, b, c and a helper that is no test: safe.
      Depth 5 selects a: unsafe.
    - s2: truth c. Both arms select d: unsafe in both. The same file c is missed.
    - s3: truth c. Unbounded selects everything through a run-all rule: safe.
      Depth 5 selects d: unsafe.
    - s4: no truth. Unbounded selects e, depth 5 nothing: safe, and not among the
      judged. e is a test file only the refused commit's reference names.
    - r1: refused. f1: failed (exit 1).

    Unbounded: 4 selections, 3 safe; 3 with a truth set, 2 safe: rate 2/3. It chose
    3 + 1 + 4 + 1 = 9 of 16 test files: skipped 0.4375. Depth 5: 1 of 4 safe, 0 of 3
    with truth; chose 1 + 1 + 1 + 0 = 3 of 16: skipped 0.8125. Answered: (4 + 1) / 6.
    Without the run-all commit: 2 with truth, 1 safe.
    """
    monkeypatch.setattr(ar, "MIN_JUDGED", 3)
    monkeypatch.setattr(ar, "MIN_ANSWERED", 0.8)
    everything = arm(["a", "b", "c", "d"])
    rows = [
        row("s1", ["a", "b"], arm(["a", "b", "c", "tests/helper.py"]), arm(["a"])),
        row("s2", ["c"], arm(["d"]), arm(["d"])),
        row("s3", ["c"], everything, arm(["d"]), run_all=True),
        row("s4", [], arm(["e"]), arm([])),
        row("r1", ["a"], REFUSED, REFUSED, reference=["a", "e"]),
        row("f1", ["a"], arm([], 1, "Traceback"), arm([], 1, "Traceback")),
    ]

    result = ar.report({"one": rows}, sample_size=6)

    assert (result["sample"], result["selections"], result["refused"]) == (6, 4, 1)
    assert result["refusals"] == {"one: Error: 5 module names map to more than one file": ["r1"]}
    assert result["failures"] == ["one@f1"]
    unbounded = result["arms"]["unbounded"]
    assert unbounded["per_project"]["one"] == {
        "commits": 4,
        "safe": 3,
        "with_truth": 3,
        "safe_with_truth": 2,
        "skipped": 0.4375,
    }
    assert unbounded["all"]["mean_skipped"] == 0.4375
    assert unbounded["misses"] == {"one:c": ["s2"]}
    depth5 = result["arms"]["depth5"]
    assert (depth5["all"]["safe"], depth5["all"]["safe_with_truth"]) == (1, 0)
    assert depth5["per_project"]["one"]["skipped"] == 0.8125
    assert depth5["misses"] == {"one:b": ["s1"], "one:c": ["s2", "s3"]}
    assert result["safe_rate"] == pytest.approx(2 / 3)
    assert result["reading"] == "not safe as a selector"
    assert result["whole_suite"] == {
        "commits": ["one@s3"],
        "with_truth_otherwise": 2,
        "safe_otherwise": 1,
    }


def test_the_skip_rate_is_the_mean_over_projects_and_not_pooled():
    """`one`: 1 of 4 chosen, skipped 0.75. `two` and `three`: 16 of 16 chosen, skipped
    0. The mean is 0.25; the median would be 0, and pooled it would be 1 - 33/36."""
    files = [f"t{i}" for i in range(16)]

    def whole(project: str) -> list[dict]:
        chosen = arm(files)
        return [row("s", [], chosen, chosen, project=project, total=16, reference=files)]

    rows = {
        "one": [row("s1", ["a"], arm(["a"]), arm(["a"]))],
        "two": whole("two"),
        "three": whole("three"),
    }
    result = ar.report(rows, sample_size=3)
    assert result["arms"]["unbounded"]["all"]["mean_skipped"] == 0.25


def test_a_report_with_too_few_answers_is_inconclusive_whatever_the_rate():
    rows = {"one": [row("s1", ["a"], arm(["a"]), arm(["a"]))]}
    result = ar.report(rows, sample_size=500)
    assert result["safe_rate"] == 1.0
    assert result["reading"] == "inconclusive: too few commits answered"


def test_an_empty_report_reads_as_inconclusive_and_does_not_divide_by_zero():
    result = ar.report({"one": []}, sample_size=0)
    assert result["safe_rate"] == 0.0
    assert result["arms"]["unbounded"]["all"]["mean_skipped"] is None
    assert result["reading"].startswith("inconclusive")


@pytest.fixture
def state(monkeypatch, tmp_path, dataset):
    monkeypatch.setattr(ar, "STATE", tmp_path / "state")
    return tmp_path / "state"


def test_run_skips_what_is_done_retries_what_failed_and_survives_a_crash(monkeypatch, state):
    """`one` has c1 and c2, `two` has d1. Before: c1 ok. c2 crashes; the batch goes
    on to d1. Each adds one whole line to its own project's ledger, and a second run
    tries only c2 again."""
    ar._ledger("one").record("one@c1", {"arms": {}})
    tried = []

    def fake(unit: dict) -> dict:
        tried.append(unit["current"])
        if unit["current"] == "c2":
            raise RuntimeError("worktree failed")
        return {**unit, "arms": {}}

    monkeypatch.setattr(ar, "measure", fake)
    ar.run(["one", "two"])
    ar.run(["one", "two"])

    assert tried == ["c2", "d1", "c2"]
    one = [json.loads(line) for line in (state / "ledger_one.jsonl").read_text().splitlines()]
    assert [(r["key"], r["status"]) for r in one] == [
        ("one@c1", "ok"),
        ("one@c2", "error"),
        ("one@c2", "error"),
    ]
    assert "worktree failed" in one[1]["error"]
    two = (state / "ledger_two.jsonl").read_text()
    assert two.endswith("\n") and json.loads(two)["current"] == "d1"


def test_an_interrupt_exits_130_and_keeps_what_was_recorded(monkeypatch, state):
    def fake(unit: dict) -> dict:
        if unit["current"] == "c2":
            raise KeyboardInterrupt
        return {**unit, "arms": {}}

    monkeypatch.setattr(ar, "measure", fake)
    with pytest.raises(SystemExit) as stopped:
        ar.run(["one", "two"])

    assert stopped.value.code == 130
    assert ar._ledger("one").is_done("one@c1")
    assert not (state / "ledger_two.jsonl").exists()


def test_the_report_stage_reads_each_projects_ledger_in_sample_order(monkeypatch, state, capsys):
    done = row("d1", ["x"], arm(["x"]), arm(["x"]), project="two", total=2, reference=["x"])
    ar._ledger("two").record("two@d1", done)

    ar._report_stage()

    shown = json.loads(capsys.readouterr().out)
    assert (shown["sample"], shown["selections"]) == (3, 1)
    assert shown["arms"]["unbounded"]["per_project"]["two"]["safe"] == 1
    assert shown["arms"]["unbounded"]["per_project"]["one"]["commits"] == 0


@pytest.mark.parametrize(("table", "code"), [("same", 0), ("different", 1)])
def test_the_reference_stage_fails_when_the_dataset_does_not_give_the_papers_row(
    monkeypatch, table, code
):
    monkeypatch.setattr(ar, "REFERENCE", {"commits": "same"})
    monkeypatch.setattr(ar, "reference_table", lambda: {"commits": table})
    with pytest.raises(SystemExit) as stopped:
        ar._reference_stage()
    assert stopped.value.code == code


def test_archy_is_run_as_a_child_and_its_answer_comes_back():
    done = ar._archy("--version")
    assert done.returncode == 0 and "archy" in done.stdout


def test_a_call_that_outlasts_its_time_is_killed_and_raises(monkeypatch, tmp_path):
    """The child sleeps 20 seconds whatever it is asked. Left alive it would hold the
    call for all 20, so raising inside 10 shows it was killed."""
    sleeper = tmp_path / "sleeper"
    sleeper.write_text("#!/bin/sh\nexec sleep 20\n")
    sleeper.chmod(0o755)
    monkeypatch.setattr(ar.sys, "executable", str(sleeper))
    monkeypatch.setattr(ar, "CALL_SECONDS", 0)
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        ar._archy("affected")
    assert time.monotonic() - started < 10


def test_absent_lists_the_sampled_commits_the_clone_does_not_hold(monkeypatch, tmp_path):
    """A repository with one commit. The sample names it and a parent that does not
    exist: only the parent is absent."""
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "PATH": os.environ["PATH"],
    }
    for command in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "one"]):
        subprocess.run(["git", "-C", str(tmp_path), *command], check=True, env=env)
    head = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()
    missing = "0" * 39 + "1"
    monkeypatch.setattr(ar, "clone_of", lambda project: tmp_path)
    monkeypatch.setattr(ar, "units", lambda project: [{"current": head, "true_parent": missing}])
    assert ar._absent("one") == [missing]
