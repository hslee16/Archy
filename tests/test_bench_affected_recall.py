"""The harness of the `affected` recall study (#1177): reading the dataset, asking
archy about one commit, and telling its four outcomes apart.

Expected values are worked by hand. Nothing here clones a project, reads the real
dataset or runs `archy affected`.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from tests.affected_recall_helpers import (
    CRASHED,
    IDENTITY,
    REFUSED,
    USAGE,
    answer,
    ar,
    arm,
    build_dataset,
    commits,
    git_in,
    row,
    study,
)


@pytest.fixture
def dataset(monkeypatch, tmp_path):
    """The two projects of `build_dataset`, as the harness's dataset."""
    build_dataset(monkeypatch, tmp_path)


def test_units_are_the_commits_ekstap_sampled_each_with_its_truth_and_true_parent(dataset):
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
    """5 commits; c2 and d3 have no truth: 2. EkstaP misses y on d1 and is safe on
    the other four. Skipped: `one` chose 2 of 8 test files (0.75); `two` chose
    1 + 2 + 2 = 5 of 6 (1/6); the mean of the two projects is 0.4583, where pooling
    the commits would give 1 - 7/14 = 0.5. EkstaP chose every test file on d2 and d3:
    2 whole-suite selections, 1 of them (d2) with a truth set. None of the real
    canaries' projects is in this dataset, so each counts 0."""
    assert ar.reference_table() == {
        "commits": 5,
        "empty": 2,
        "safe": 4,
        "whole_suite": 2,
        "whole_suite_with_truth": 1,
        "mean_skipped": 0.4583,
        "canaries": [0, 0, 0],
    }


def test_the_reference_table_counts_the_commits_with_each_canary_in_their_truth(
    dataset, monkeypatch
):
    """x is in the truth set of d1 and d2 of `two`; `a` of c1 only in `one`; a
    project the dataset does not have counts 0."""
    monkeypatch.setattr(ar, "CANARIES", (("two", "x"), ("one", "a"), ("absent", "a")))
    assert ar.reference_table()["canaries"] == [2, 1, 0]


def test_a_selection_is_safe_when_it_holds_the_whole_truth_set():
    assert ar.is_safe(["a", "b"], ["b", "c", "a"])
    assert not ar.is_safe(["a", "b"], ["a", "c"])
    assert ar.is_safe([], [])


def test_universe_is_every_test_file_named_in_a_truth_set_or_a_reference_selection(dataset):
    assert ar.universe(ar.units("one")) == {"a", "b"}
    assert ar.universe(ar.units("two")) == {"x", "y"}
    assert ar.universe([{"truth": ["t"], "reference": ["r"]}]) == {"t", "r"}


def test_the_reference_skip_rate_is_the_mean_of_the_projects_and_not_the_median(monkeypatch):
    """Three projects of one commit with 4 test files each. EkstaP chose 1 on the
    first (skipped 0.75) and all 4 on the others (skipped 0). The mean is 0.25; the
    median would be 0. The two whole-suite commits both have a truth set."""
    files = ["a", "b", "c", "d"]
    chosen = {"p1": ["a"], "p2": files, "p3": files}
    monkeypatch.setattr(ar, "PROJECTS", dict.fromkeys(chosen, ("", "", "")))
    monkeypatch.setattr(
        ar,
        "units",
        lambda project: [{"truth": ["a"], "total_tests": 4, "reference": chosen[project]}],
    )
    table = ar.reference_table()
    assert table["mean_skipped"] == 0.25
    assert (table["whole_suite"], table["whole_suite_with_truth"]) == (2, 2)


def test_relative_paths_resolve_the_checkout_and_not_a_test_file_that_is_a_link(tmp_path):
    """The checkout is reached through a symlinked directory, as a temporary directory
    is on macOS. One printed test file is itself a symlink to a file elsewhere in the
    tree: it keeps its own name."""
    real = tmp_path / "real"
    (real / "tests").mkdir(parents=True)
    (real / "pkg").mkdir()
    (real / "pkg" / "target.py").write_text("")
    (real / "tests" / "test_link.py").symlink_to(real / "pkg" / "target.py")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)

    printed = f"{link}/tests/test_link.py\n\n{real}/pkg/tests/test_a.py\n"

    assert ar._relative(printed, link) == ["pkg/tests/test_a.py", "tests/test_link.py"]


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        (["[archy] warning: x", "Error: two files", "  bad: a, b"], ["Error: two files"]),
        (["Traceback", "  File", "RuntimeError: boom"], ["RuntimeError: boom"]),
        ([], []),
    ],
)
def test_the_reason_is_archys_error_line_or_else_its_last_line(said, expected):
    assert ar._reason(said) == expected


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
        "usage": False,
        "said": ["six"],
        "notes": ["two", "three", "four", "five", "six"],
    }


def test_select_marks_a_command_line_archy_did_not_accept(monkeypatch, tmp_path):
    usage = "[archy] note\nUsage: archy affected [OPTIONS]\n\nError: No such option: --quite\n"
    monkeypatch.setattr(ar, "_archy", lambda *args: answer(2, "", usage))
    asked = ar.select(tmp_path, "abc", None)
    assert (asked["usage"], asked["exit"]) == (True, 2)


def test_diagnose_asks_for_json_with_no_depth_and_keeps_the_named_fields(monkeypatch, tmp_path):
    asked = []
    payload = dict.fromkeys(ar.DIAGNOSTICS, False) | {"changed": ["a", "b"], "other": 1}

    def fake(*args: str) -> subprocess.CompletedProcess[str]:
        asked.append(args)
        return answer(0, json.dumps(payload))

    monkeypatch.setattr(ar, "_archy", fake)
    assert ar.diagnose(tmp_path, "abc") == {
        "exit": 0,
        "changed": 2,
        **dict.fromkeys(ar.DIAGNOSTICS, False),
    }
    assert asked == [("affected", str(tmp_path), "--since", "abc", "--json")]
    monkeypatch.setattr(ar, "_archy", lambda *args: answer(2, "", "Error: no"))
    assert ar.diagnose(tmp_path, "abc") == {"exit": 2}


def timed_out(*args: str) -> subprocess.CompletedProcess[str]:
    raise subprocess.TimeoutExpired(["archy"], 1)


@pytest.mark.parametrize(
    "fake",
    [timed_out, lambda *args: answer(0, "not json"), lambda *args: answer(0, '{"changed": []}')],
)
def test_diagnose_records_that_the_json_form_could_not_be_had_and_does_not_raise(
    monkeypatch, tmp_path, fake
):
    """A call that outlasts its time, output that is not JSON, and JSON without the
    named fields: each is recorded, so the selection is still judged."""
    monkeypatch.setattr(ar, "_archy", fake)
    found = ar.diagnose(tmp_path, "abc")
    assert found["exit"] is None
    assert found["error"]


def answers(monkeypatch, *given: dict) -> list:
    """Make `select` give `given` in turn; the list of what it was asked."""
    asked = []
    left = iter(given)

    def fake(tree: Path, since: str, depth: int | None) -> dict:
        asked.append((since, depth))
        return next(left)

    monkeypatch.setattr(ar, "select", fake)
    return asked


def test_a_selection_or_a_refusal_is_asked_once(monkeypatch, tmp_path):
    asked = answers(monkeypatch, REFUSED)
    assert ar._settled(tmp_path, "abc", 5) == REFUSED
    assert asked == [("abc", 5)]


def test_a_crash_is_asked_again_and_is_archys_when_it_repeats(monkeypatch, tmp_path):
    asked = answers(monkeypatch, CRASHED, dict(CRASHED))
    assert ar._settled(tmp_path, "abc", None) == CRASHED
    assert asked == [("abc", None), ("abc", None)]


@pytest.mark.parametrize("again", [arm(["a"]), arm([], 1, "ImportError: gone"), arm([], 70, "")])
def test_a_crash_that_does_not_repeat_raises_so_the_commit_is_tried_again(
    monkeypatch, tmp_path, again
):
    """The second answer is a selection, a crash with another last line, or a crash
    with another exit code: none is the same crash."""
    answers(monkeypatch, arm([], 1, ""), again)
    with pytest.raises(RuntimeError, match="did not repeat"):
        ar._settled(tmp_path, "abc", None)


def test_span_counts_the_commits_from_the_parent_and_raises_when_one_is_missing(tmp_path):
    """Three commits. From the first to the third is 2; from the second, 1. A parent
    the clone does not hold is the harness's failure, never archy's refusal."""
    first, second, third = commits(tmp_path, 3)
    assert ar._span(tmp_path, {"true_parent": first, "current": third}) == 2
    assert ar._span(tmp_path, {"true_parent": second, "current": third}) == 1
    with pytest.raises(LookupError):
        ar._span(tmp_path, {"true_parent": "0" * 39 + "1", "current": third})


def test_measure_runs_every_arm_on_a_checkout_of_the_commit(monkeypatch, tmp_path):
    seen = []

    @contextmanager
    def fake_worktree(clone: Path, ref: str):
        seen.append((clone, ref))
        yield tmp_path

    monkeypatch.setattr(ar, "worktree_at", fake_worktree)
    monkeypatch.setattr(ar, "_span", lambda clone, unit: 7)
    monkeypatch.setattr(ar, "_settled", lambda tree, since, depth: {"since": since, "depth": depth})
    monkeypatch.setattr(ar, "diagnose", lambda tree, since: {"since": since})
    unit = {"project": "one", "current": "c1", "true_parent": "p1", "truth": []}

    row = ar.measure(unit, IDENTITY)

    assert seen == [(ar.clone_of("one"), "c1")]
    assert row["arms"] == {
        "unbounded": {"since": "p1", "depth": None},
        "depth5": {"since": "p1", "depth": 5},
    }
    assert row["diagnostics"] == {"since": "p1"}
    assert (row["current"], row["span"], row["archy"]) == ("c1", 7, IDENTITY)


SIGNALLED = arm([], -9, "")


@pytest.mark.parametrize(
    ("unbounded", "depth5", "expected"),
    [
        (arm(["a"]), arm([]), ("selection", "selection")),
        (arm(["a"]), REFUSED, ("selection", "refusal")),
        (REFUSED, CRASHED, ("refusal", "crash")),
        (arm([], 70, "boom"), arm([], 1, "boom"), ("crash", "crash")),
        (USAGE, arm(["a"]), ("failure", "selection")),
        (SIGNALLED, arm(["a"]), ("failure", "selection")),
    ],
)
def test_outcome_reads_each_arm_alone(unbounded, depth5, expected):
    """An arm's outcome is its own exit code: 0 a selection, 2 a refusal, anything
    else archy's crash. A command line archy did not accept and a child ended by a
    signal are the harness's failures. The JSON form failing changes nothing."""
    judged = row("c", [], unbounded, depth5, json_exit=1)
    assert (ar.outcome(judged), ar.outcome(judged, "depth5")) == expected


def test_the_fixed_numbers_are_the_pre_registrations():
    assert (ar.AGREES_AT, ar.NOT_SAFE_BELOW, ar.MIN_ANSWERED) == (0.99, 0.95, 0.95)
    assert (ar.MIN_JUDGED, ar.MIN_NARROW, ar.NARROW_BELOW) == (300, 30, 0.5)
    assert (study.CALL_SECONDS, ar.VERDICT_ARM) == (1800, "unbounded")
    assert ar.ARMS == {"unbounded": None, "depth5": 5}
    assert ar.DATASET_PIN == "f1acdae0f2b2d1ed6e3e2956d510db49bb7c276f"
    assert ar.REFERENCE == {
        "commits": 500,
        "empty": 51,
        "safe": 500,
        "mean_skipped": 0.0742,
        "whole_suite": 462,
        "whole_suite_with_truth": 432,
        "canaries": [16, 18, 40],
    }
    assert ar.CANARIES == (
        ("loguru", "tests/test_defaults.py"),
        ("xarray", "test_duck_array_wrapping.py"),
        ("sphinx", "test_templating.py"),
    )


def test_archy_is_run_as_a_child_and_its_answer_comes_back():
    done = ar._archy("--version")
    assert done.returncode == 0 and "archy" in done.stdout


def test_archy_runs_with_a_fixed_hash_seed_and_without_inherited_git_variables(
    monkeypatch, tmp_path
):
    printer = tmp_path / "printer"
    printer.write_text('#!/bin/sh\necho "seed=$PYTHONHASHSEED git=$GIT_DIR"\n')
    printer.chmod(0o755)
    monkeypatch.setattr(study.sys, "executable", str(printer))
    monkeypatch.setenv("GIT_DIR", str(tmp_path))
    monkeypatch.setenv("PYTHONHASHSEED", "123")
    assert ar._archy("affected").stdout == "seed=0 git=\n"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_call_that_outlasts_its_time_is_killed_with_its_children_and_raises(
    monkeypatch, tmp_path
):
    """The child starts a grandchild that sleeps 30 seconds, writes the grandchild's
    pid and waits for it. At the time limit the call raises, and the grandchild is
    gone too: killing the child alone would leave it running."""
    noted = tmp_path / "pid"
    sleeper = tmp_path / "sleeper"
    sleeper.write_text(f"#!/bin/sh\nsleep 30 &\necho $! > {noted}\nwait\n")
    sleeper.chmod(0o755)
    monkeypatch.setattr(study.sys, "executable", str(sleeper))
    monkeypatch.setattr(study, "CALL_SECONDS", 2)
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        ar._archy("affected")
    assert time.monotonic() - started < 20
    grandchild = int(noted.read_text())
    deadline = time.monotonic() + 5
    while _alive(grandchild) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(grandchild)


def test_the_identity_is_the_checkouts_commit_whether_it_is_on_main_and_whether_it_is_clean(
    monkeypatch, tmp_path
):
    """A repository standing in for archy's checkout, with one tracked file. Its
    first commit is what `origin/main` points at: on main and clean. A second commit
    is not on main. An edit to the tracked file makes it dirty; an untracked file
    alone would not."""
    git_in(tmp_path, "init", "-q")
    (tmp_path / "tracked.py").write_text("one = 1\n")
    git_in(tmp_path, "add", "tracked.py")
    git_in(tmp_path, "commit", "-q", "-m", "first")
    first = git_in(tmp_path, "rev-parse", "HEAD")
    git_in(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    (tmp_path / "untracked.py").write_text("")
    monkeypatch.setattr(study, "REPO_ROOT", tmp_path)

    identity = ar.archy_identity()
    assert "archy" in identity["version"]
    assert identity == {**identity, "commit": first, "dirty": False, "on_main": True}

    git_in(tmp_path, "commit", "-q", "--allow-empty", "-m", "second")
    second = git_in(tmp_path, "rev-parse", "HEAD")
    assert ar.archy_identity() == {**identity, "commit": second, "on_main": False}

    (tmp_path / "tracked.py").write_text("one = 2\n")
    assert ar.archy_identity()["dirty"] is True


def test_absent_lists_the_sampled_commits_and_parents_the_clone_does_not_hold(
    monkeypatch, tmp_path
):
    """A repository with one commit. One unit names it with a parent that does not
    exist; another names a commit that does not exist with it as the parent."""
    (head,) = commits(tmp_path, 1)
    no_parent, no_commit = "0" * 39 + "1", "0" * 39 + "2"
    sample = [
        {"current": head, "true_parent": no_parent},
        {"current": no_commit, "true_parent": head},
    ]
    monkeypatch.setattr(ar, "clone_of", lambda project: tmp_path)
    monkeypatch.setattr(ar, "units", lambda project: sample)
    assert ar._absent("one") == [no_parent, no_commit]
