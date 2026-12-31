"""Something keeps `uv.lock` moving, and something tests what a new install resolves (#1889)."""

from __future__ import annotations

from pathlib import Path

import yaml

GITHUB = Path(__file__).resolve().parent.parent / ".github"


def _load(relative: str) -> dict:
    return yaml.safe_load((GITHUB / relative).read_text(encoding="utf-8"))


def test_dependabot_updates_the_lockfile_and_not_only_the_ranges():
    """The `pip` updater never refreshed `uv.lock`: tree-sitter sat at 0.25.2
    for seven months while new installs moved to 0.27.0."""
    ecosystems = [entry["package-ecosystem"] for entry in _load("dependabot.yml")["updates"]]

    assert "uv" in ecosystems
    assert "pip" not in ecosystems  # two updaters for one manifest open duelling pull requests
    assert "github-actions" in ecosystems


def test_a_scheduled_job_runs_the_whole_suite_outside_the_lock():
    workflow = _load("workflows/upstream.yml")
    triggers = workflow[True]  # YAML reads the key `on` as a boolean
    job = workflow["jobs"]["newest"]
    runs = [step.get("run", "") for step in job["steps"]]

    assert triggers["schedule"], "nothing would run it"
    assert any("uv sync --upgrade --extra contracts" in run for run in runs)
    # The whole suite, on the environment just resolved: no marker, no re-sync.
    assert runs[-1] == "uv run --no-sync pytest -q"
    assert all("continue-on-error" not in step for step in job["steps"])
    assert set(job["strategy"]["matrix"]["python"]) == {"3.10", "3.12"}
