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


def test_no_concurrency_group_can_cancel_a_merges_run():
    """A group keeps one pending run and cancels the others, which lost rows."""
    assert "concurrency" not in DOC
    assert "concurrency" not in DOC["jobs"]["history"]


def test_the_workflow_users_copy_has_no_concurrency_group_either():
    """The page recommended the group after archy's own workflow dropped it (#1881)."""
    page = (WORKFLOW.parents[2] / "docs" / "SCORE_TREND_CI.md").read_text(encoding="utf-8")
    blocks = [part.split("```", 1)[0] for part in page.split("```yaml\n")[1:]]
    workflows = [doc for doc in map(yaml.safe_load, blocks) if "jobs" in doc]

    assert workflows, "the page shows a workflow to copy"
    for copied in workflows:
        steps = copied["jobs"]["history"]["steps"]
        assert any(step.get("with", {}).get("command") == "history" for step in steps)
        assert "concurrency" not in copied
        assert "concurrency" not in copied["jobs"]["history"]


def test_it_records_with_the_local_action():
    steps = DOC["jobs"]["history"]["steps"]
    action = [s for s in steps if s.get("uses") == "./"]

    assert len(action) == 1
    assert action[0]["with"] == {"command": "history", "record": "true"}


def test_it_publishes_the_chart_after_recording():
    steps = DOC["jobs"]["history"]["steps"]
    order = [s.get("uses") or s.get("run") for s in steps]

    assert order.index("./") < order.index("uv run --python 3.12 python scripts/publish_score.py")
