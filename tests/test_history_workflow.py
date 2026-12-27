"""The workflow that records archy's own score on every merge to main (#612)."""

from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "history.yml"
DOC = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
# PyYAML reads the bare key `on` as the boolean True.
TRIGGER = DOC.get("on", DOC.get(True))


def test_it_runs_on_pushes_to_main_and_never_on_a_pull_request():
    assert TRIGGER == {"push": {"branches": ["main"]}}


def test_it_holds_the_one_write_permission_it_needs_and_no_other():
    assert DOC["permissions"] == {"contents": "write"}


def test_two_merges_queue_instead_of_cancelling_a_write_in_flight():
    assert DOC["concurrency"]["group"] == "archy-history"
    assert DOC["concurrency"]["cancel-in-progress"] is False


def test_it_records_with_the_local_action():
    steps = DOC["jobs"]["history"]["steps"]
    action = [s for s in steps if s.get("uses") == "./"]

    assert len(action) == 1
    assert action[0]["with"] == {"command": "history", "record": "true"}
