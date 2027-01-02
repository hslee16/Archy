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
    # A change to the job or to the script it runs is tried on its own pull request.
    assert set(triggers["pull_request"]["paths"]) == {
        ".github/workflows/upstream.yml",
        "scripts/ceilings.py",
    }
    # The whole suite, on the environment just resolved: no marker, no re-sync.
    assert runs[-1] == "uv run --no-sync pytest -q -rs"
    assert "continue-on-error" not in job and "if" not in job
    assert all("continue-on-error" not in step for step in job["steps"])
    # The oldest Python archy supports, the one CI uses, and the newest released.
    assert set(job["strategy"]["matrix"]["python"]) == {"3.10", "3.12", "3.15"}
    assert workflow["permissions"] == {"contents": "read"}


def test_the_resolve_step_upgrades_the_lock_and_installs_it_as_rewritten():
    job = _load("workflows/upstream.yml")["jobs"]["newest"]
    [resolve] = [step for step in job["steps"] if "uv sync" in step.get("run", "")]
    # The commands only: the script's comments name these commands too, and a
    # check on the whole text passed with the upgrade itself removed.
    commands = [line.strip() for line in resolve["run"].splitlines()]
    commands = [line for line in commands if line and not line.startswith("#")]
    upgrade = 'uv lock --upgrade 2>&1 | tee "$RUNNER_TEMP/upgrade.txt"'
    # The lock is rewritten to the newest versions, then installed as rewritten.
    assert commands.index(upgrade) < commands.index("uv sync --extra contracts")
    assert "git checkout" not in resolve["run"] and "--frozen" not in resolve["run"]
    # The resolve is piped to tee: without pipefail its failure would be lost.
    assert commands.index("set -o pipefail") < commands.index(upgrade)
    # The job summary lists what moved, from the resolve's own output.
    assert any(line.startswith("grep -E '^(Updated|Added|Removed) '") for line in commands)
    # Each leg installs for its own interpreter, or both would test one.
    assert resolve["env"] == {"UV_PYTHON": "${{ matrix.python }}"}


def test_dependabot_leaves_alone_the_two_packages_ci_needs_where_the_lock_has_them():
    """The lock is the only run on the bottom of the import-linter range and
    the only full run on mcp 1.x; a refresh of everything would end both."""
    [entry] = [e for e in _load("dependabot.yml")["updates"] if e["package-ecosystem"] == "uv"]
    ignored = {rule["dependency-name"]: rule.get("update-types") for rule in entry["ignore"]}

    assert ignored["import-linter"] is None  # every update
    assert ignored["grimp"] is None  # import-linter's own library moves with it
    assert ignored["mcp"] == ["version-update:semver-major"]
    assert entry["allow"] == [{"dependency-type": "all"}]
    assert entry["directory"] == "/"


def test_a_release_above_a_ceiling_is_announced_by_the_weekly_workflow():
    """Dependabot is told to ignore import-linter, so it no longer opens the
    pull request that said a release above the ceiling exists (#765)."""
    job = _load("workflows/upstream.yml")["jobs"]["ceilings"]
    runs = [step["run"] for step in job["steps"] if "run" in step]

    assert runs == ["python3 scripts/ceilings.py"]
    # Not after the suite job: a failing suite would then skip the announcement.
    assert not {"continue-on-error", "if", "needs"} & job.keys()
    assert all("continue-on-error" not in step and "if" not in step for step in job["steps"])
