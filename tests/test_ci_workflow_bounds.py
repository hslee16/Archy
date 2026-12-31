"""Every CI job has a time limit, and a superseded pull-request run is cancelled (#1887)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
FILES = sorted(WORKFLOWS.glob("*.y*ml"))
CANCELLING = ("ci.yml", "install.yml", "smoke.yml", "score-delta.yml")
GROUP = "${{ github.workflow }}-${{ github.event.pull_request.number || github.run_id }}"


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _jobs() -> list[tuple[str, str, dict]]:
    return [(f.name, job, body) for f in FILES for job, body in _load(f.name)["jobs"].items()]


def test_the_workflows_are_found():
    """Or every test below passes over nothing."""
    assert {"ci.yml", "history.yml", "publish.yml"} <= {f.name for f in FILES}
    assert len(_jobs()) >= 14


@pytest.mark.parametrize(("workflow", "job", "body"), _jobs(), ids=lambda v: str(v)[:40])
def test_a_job_that_runs_steps_has_a_time_limit(workflow, job, body):
    if "uses" in body:
        # A job that calls a reusable workflow takes no limit: the called jobs carry it.
        assert "timeout-minutes" not in body
        return

    limit = body.get("timeout-minutes")

    assert isinstance(limit, int), f"{workflow}: job `{job}` has no timeout-minutes"
    assert 1 <= limit <= 30, f"{workflow}: job `{job}` allows {limit} minutes"


@pytest.mark.parametrize("name", CANCELLING)
def test_a_second_push_to_a_pull_request_cancels_the_first(name):
    concurrency = _load(name)["concurrency"]

    # The group is the pull request, or the run itself for anything else: a push
    # to main shares a group with nothing, so it is neither cancelled nor queued.
    assert concurrency == {"group": GROUP, "cancel-in-progress": True}


def test_the_history_workflow_still_drops_no_run():
    """It appends one row per commit to a branch; a cancelled run is a lost row."""
    workflow = _load("history.yml")

    assert "concurrency" not in workflow
    assert all("concurrency" not in job for job in workflow["jobs"].values())
