"""The stages of the `affected` recall study (#1177): the resumable run and its
ledger, and the fetch, reference and report stages. Nothing is cloned or measured.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.affected_recall_helpers import (
    IDENTITY,
    answer,
    answered,
    ar,
    arm,
    build_dataset,
    ledger_rows,
    row,
)


@pytest.fixture
def dataset(monkeypatch, tmp_path):
    """The two projects of `build_dataset`, as the harness's dataset."""
    build_dataset(monkeypatch, tmp_path)


@pytest.fixture
def state(monkeypatch, tmp_path, dataset):
    monkeypatch.setattr(ar, "STATE", tmp_path / "state")
    monkeypatch.setattr(ar, "archy_identity", lambda: IDENTITY)
    monkeypatch.setattr(ar, "_check_dataset", lambda: None)
    return tmp_path / "state"


def run_exits(projects: list[str]) -> str | int | None:
    """The exit code of a run that is expected to end with one."""
    with pytest.raises(SystemExit) as stopped:
        ar.run(projects)
    return stopped.value.code


def test_run_skips_what_is_done_retries_what_failed_and_survives_a_crash(monkeypatch, state):
    """`one` has c1 and c2, `two` has d1, d2 and d3. Before: c1 ok. Measuring c2
    raises; the batch goes on through `two`. Each adds one whole line to its own
    project's ledger, a run that leaves an error exits 1, and a second run tries
    only c2 again."""
    ar._ledger("one").record("one@c1", answered({"current": "c1"}))
    tried = []

    def fake(unit: dict, identity: dict) -> dict:
        tried.append(unit["current"])
        if unit["current"] == "c2":
            raise RuntimeError("worktree failed")
        assert identity == IDENTITY
        return answered(unit)

    monkeypatch.setattr(ar, "measure", fake)
    assert run_exits(["one", "two"]) == 1
    assert run_exits(["one", "two"]) == 1

    assert tried == ["c2", "d1", "d2", "d3", "c2"]
    assert ledger_rows(state / "ledger_one.jsonl") == [
        ("one@c1", "ok"),
        ("one@c2", "error"),
        ("one@c2", "error"),
    ]
    assert "worktree failed" in (state / "ledger_one.jsonl").read_text()
    two = (state / "ledger_two.jsonl").read_text()
    assert two.endswith("\n")
    assert ledger_rows(state / "ledger_two.jsonl") == [
        ("two@d1", "ok"),
        ("two@d2", "ok"),
        ("two@d3", "ok"),
    ]


def test_a_refusal_and_a_crash_are_done_and_a_returned_failure_is_tried_again(monkeypatch, state):
    """`two` has d1, d2 and d3. d1 is refused (exit 2 everywhere) and d2 crashes
    (exit 1 everywhere): both are answers and are not asked again. d3 comes back
    with its depth 5 arm ended by a signal, though the unbounded arm selected: a
    failure in either arm is an error row, asked again on the second run."""
    tried = []

    def fake(unit: dict, identity: dict) -> dict:
        tried.append(unit["current"])
        if unit["current"] == "d3":
            return {**answered(unit), "arms": {"unbounded": arm([]), "depth5": arm([], -9)}}
        return answered(unit, code=2 if unit["current"] == "d1" else 1)

    monkeypatch.setattr(ar, "measure", fake)
    assert run_exits(["two"]) == 1
    assert run_exits(["two"]) == 1

    assert tried == ["d1", "d2", "d3", "d3"]
    kept = json.loads((state / "ledger_two.jsonl").read_text().splitlines()[-1])
    assert kept["arms"]["depth5"] == arm([], -9), "the failed row is written whole"
    assert ledger_rows(state / "ledger_two.jsonl") == [
        ("two@d1", "ok"),
        ("two@d2", "ok"),
        ("two@d3", "error"),
        ("two@d3", "error"),
    ]


def test_a_run_with_nothing_left_in_error_returns_and_does_not_measure_twice(monkeypatch, state):
    tried = []
    monkeypatch.setattr(ar, "measure", lambda unit, identity: tried.append(1) or answered(unit))
    ar.run(["one"])
    ar.run(["one"])
    assert len(tried) == 2


def test_a_run_stops_at_a_row_another_archy_measured(monkeypatch, state):
    """c1 has an "ok" row from this archy and c2 one from another commit of archy.
    The archy of the rows already recorded is binding: the run stops, naming c2,
    and measures nothing."""
    ar._ledger("one").record("one@c1", answered({"current": "c1"}))
    ar._ledger("one").record("one@c2", {**answered({"current": "c2"}), "archy": {"commit": "old"}})
    monkeypatch.setattr(ar, "measure", lambda unit, identity: pytest.fail("measured"))
    stopped = str(run_exits(["one", "two"]))
    assert "one@c2" in stopped and "another archy" in stopped
    assert "start again from an empty ledger and say so in the result" in stopped


def test_a_run_stops_and_records_nothing_when_archy_changes_under_it(monkeypatch, state):
    """The checkout archy runs from is at IDENTITY when the run starts and at
    another commit once c1 has been measured: c1 is not recorded and c2 not tried."""
    seen = iter([IDENTITY, {**IDENTITY, "commit": "moved"}])
    monkeypatch.setattr(ar, "archy_identity", lambda: next(seen))
    tried = []
    monkeypatch.setattr(
        ar, "measure", lambda unit, identity: tried.append(unit["current"]) or answered(unit)
    )
    assert "archy changed" in str(run_exits(["one"]))
    assert tried == ["c1"]
    assert not (state / "ledger_one.jsonl").exists()


def test_a_projects_ledger_is_read_when_the_run_reaches_it(monkeypatch, state):
    """While this run is on `one`, another process finishes d1 of `two`. The run
    finds that row when it gets to `two`, and measures d2 and d3 only."""
    tried = []

    def fake(unit: dict, identity: dict) -> dict:
        tried.append(unit["current"])
        if unit["current"] == "c2":
            ar._ledger("two").record("two@d1", answered({"current": "d1"}))
        return answered(unit)

    monkeypatch.setattr(ar, "measure", fake)
    ar.run(["one", "two"])
    assert tried == ["c1", "c2", "d2", "d3"]
    assert [key for key, _ in ledger_rows(state / "ledger_two.jsonl")] == [
        "two@d1",
        "two@d2",
        "two@d3",
    ]


def test_one_archy_is_held_to_across_the_projects_of_a_run(monkeypatch, state):
    """`one` (c1, c2) is measured at IDENTITY: one look when the run starts and one
    after each commit. The look after d1, the first commit of `two`, finds another
    commit: d1 is not recorded, though `two`'s ledger has no row to disagree with."""
    seen = iter([IDENTITY] * 3 + [{**IDENTITY, "commit": "moved"}])
    monkeypatch.setattr(ar, "archy_identity", lambda: next(seen))
    tried = []
    monkeypatch.setattr(
        ar, "measure", lambda unit, identity: tried.append(unit["current"]) or answered(unit)
    )
    assert run_exits(["one", "two"]) == "archy changed under the run at two@d1; it is not recorded"
    assert tried == ["c1", "c2", "d1"]
    assert ledger_rows(state / "ledger_one.jsonl") == [("one@c1", "ok"), ("one@c2", "ok")]
    assert not (state / "ledger_two.jsonl").exists()


def test_a_checkout_that_turns_dirty_under_the_run_is_a_change_and_not_a_refusal(
    monkeypatch, state
):
    """Only the look that starts the run has to be measurable."""
    seen = iter([IDENTITY, {**IDENTITY, "dirty": True}])
    monkeypatch.setattr(ar, "archy_identity", lambda: next(seen))
    monkeypatch.setattr(ar, "measure", lambda unit, identity: answered(unit))
    assert run_exits(["one"]) == "archy changed under the run at one@c1; it is not recorded"


def test_an_interrupt_while_the_next_project_is_loaded_exits_as_any_other(
    monkeypatch, state, capsys
):
    real = ar.units

    def units(project: str) -> list[dict]:
        if project == "two":
            raise KeyboardInterrupt
        return real(project)

    monkeypatch.setattr(ar, "units", units)
    monkeypatch.setattr(ar, "measure", lambda unit, identity: answered(unit))
    assert run_exits(["one", "two"]) == 130
    assert "run the same command again to resume" in capsys.readouterr().err
    assert ledger_rows(state / "ledger_one.jsonl") == [("one@c1", "ok"), ("one@c2", "ok")]


@pytest.mark.parametrize("identity", [{**IDENTITY, "dirty": True}, {**IDENTITY, "on_main": False}])
def test_a_run_refuses_an_archy_that_is_dirty_or_not_on_main(monkeypatch, state, identity):
    monkeypatch.setattr(ar, "archy_identity", lambda: identity)
    monkeypatch.setattr(ar, "measure", lambda unit, identity: pytest.fail("measured"))
    assert "origin/main" in str(run_exits(["one"]))


def dataset_found(monkeypatch, head: str = "pin", edited: str = "", table: str = "same") -> None:
    """Make the dataset look as given: its HEAD, its uncommitted edits and its row."""
    said = {"rev-parse": head, "status": edited}
    monkeypatch.setattr(ar, "DATASET_PIN", "pin")
    monkeypatch.setattr(ar, "REFERENCE", "same")
    monkeypatch.setattr(ar, "git", lambda *args: answer(0, f"{said[args[2]]}\n"))
    monkeypatch.setattr(ar, "reference_table", lambda: table)


def test_the_dataset_check_passes_the_pinned_commit_unedited_with_the_papers_row(monkeypatch):
    dataset_found(monkeypatch)
    ar._check_dataset()


@pytest.mark.parametrize(
    "wrong", [{"head": "other"}, {"edited": " M gt_one.json"}, {"table": "different"}]
)
def test_the_dataset_check_stops_on_another_commit_an_edit_or_another_row(monkeypatch, wrong):
    dataset_found(monkeypatch, **wrong)
    with pytest.raises(SystemExit):
        ar._check_dataset()


@pytest.mark.parametrize("stage", ["run", "report"])
def test_the_run_and_the_report_check_the_dataset_first(monkeypatch, state, stage):
    def bad() -> None:
        raise SystemExit("bad dataset")

    monkeypatch.setattr(ar, "_check_dataset", bad)
    monkeypatch.setattr(ar, "measure", lambda unit, identity: pytest.fail("measured"))
    with pytest.raises(SystemExit, match="bad dataset"):
        ar.run(["one"]) if stage == "run" else ar._report_stage()


def test_an_interrupt_exits_130_and_keeps_what_was_recorded(monkeypatch, state):
    def fake(unit: dict, identity: dict) -> dict:
        if unit["current"] == "c2":
            raise KeyboardInterrupt
        return answered(unit)

    monkeypatch.setattr(ar, "measure", fake)
    with pytest.raises(SystemExit) as stopped:
        ar.run(["one", "two"])

    assert stopped.value.code == 130
    assert ar._ledger("one").is_done("one@c1")
    assert not (state / "ledger_two.jsonl").exists()


def test_the_report_stage_reads_every_projects_ledger_against_the_whole_sample(
    monkeypatch, state, capsys
):
    """d1 and d3 of `two` are recorded; d2 and both commits of `one` are not."""
    for current, truth in (("d3", []), ("d1", ["x"])):
        done = row(current, truth, arm(["x"]), arm(["x"]), project="two", total=2)
        ar._ledger("two").record(f"two@{current}", done)

    ar._report_stage()

    shown = json.loads(capsys.readouterr().out)
    assert (shown["sample"], shown["selections"]) == (5, 2)
    assert shown["unanswered"] == ["one@c1", "one@c2", "two@d2"]
    assert shown["arms"]["unbounded"]["per_project"]["two"]["safe_with_truth"] == 1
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


@pytest.mark.parametrize(("still_absent", "code"), [([], 0), (["abc"], 1)])
def test_the_fetch_stage_asks_for_absent_commits_by_name_and_fails_if_any_stay_absent(
    monkeypatch, dataset, still_absent, code
):
    """Each project's clone lacks `abc` at first. The stage fetches it by name, and
    exits 1 if it is still absent afterwards in `one`, the first project, even
    though nothing is absent in `two`, the last."""
    asked = []
    looked = []

    def fake_git(*args: str) -> subprocess.CompletedProcess[str]:
        asked.append(args[2:])
        return answer(0)

    def fake_absent(project: str) -> list[str]:
        looked.append(project)
        if looked.count(project) == 1:
            return ["abc"]
        return still_absent if project == "one" else []

    monkeypatch.setattr(ar, "git", fake_git)
    monkeypatch.setattr(ar, "_clone", lambda url, where: None)
    monkeypatch.setattr(ar, "_absent", fake_absent)
    with pytest.raises(SystemExit) as stopped:
        ar._fetch_stage()

    assert stopped.value.code == code
    assert asked.count(("fetch", "--quiet", "origin", "abc")) == 2
