"""The stages of the `affected` recall study (#1177): the resumable run and its
ledger, and the fetch, reference and report stages. Nothing is cloned or measured.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.affected_recall_helpers import (
    IDENTITY,
    USAGE,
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
    return tmp_path / "state"


def test_run_skips_what_is_done_retries_what_failed_and_survives_a_crash(monkeypatch, state):
    """`one` has c1 and c2, `two` has d1, d2 and d3. Before: c1 ok. Measuring c2
    raises; the batch goes on through `two`. Each adds one whole line to its own
    project's ledger, and a second run tries only c2 again."""
    ar._ledger("one").record("one@c1", answered({"current": "c1"}))
    tried = []

    def fake(unit: dict, identity: dict) -> dict:
        tried.append(unit["current"])
        if unit["current"] == "c2":
            raise RuntimeError("worktree failed")
        assert identity == IDENTITY
        return answered(unit)

    monkeypatch.setattr(ar, "measure", fake)
    ar.run(["one", "two"])
    ar.run(["one", "two"])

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
    with a command line archy did not accept: a failure, recorded as an error row
    and asked again on the second run."""
    tried = []

    def fake(unit: dict, identity: dict) -> dict:
        tried.append(unit["current"])
        if unit["current"] == "d3":
            return {**answered(unit, code=2), "arms": {"unbounded": USAGE, "depth5": USAGE}}
        return answered(unit, code=2 if unit["current"] == "d1" else 1)

    monkeypatch.setattr(ar, "measure", fake)
    ar.run(["two"])
    ar.run(["two"])

    assert tried == ["d1", "d2", "d3", "d3"]
    assert ledger_rows(state / "ledger_two.jsonl") == [
        ("two@d1", "ok"),
        ("two@d2", "ok"),
        ("two@d3", "error"),
        ("two@d3", "error"),
    ]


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
