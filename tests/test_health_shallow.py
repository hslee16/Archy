"""`health --churn` says when a shallow clone truncated the history (#1951)."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_runs import run_health
from tests.git_helpers import git, init_git_repo


def _shallow(tmp_path: Path) -> Path:
    full = tmp_path / "full"
    (full / "pkg").mkdir(parents=True)
    (full / "pkg" / "__init__.py").write_text("")
    init_git_repo(full)
    git(full, "add", "-A")
    git(full, "commit", "-qm", "one")
    (full / "pkg" / "a.py").write_text("x = 1\n")
    git(full, "add", "-A")
    git(full, "commit", "-qm", "two")
    git(tmp_path, "clone", "-q", "--depth", "1", full.as_uri(), "shallow")
    return tmp_path / "shallow"


@pytest.mark.parametrize("churn", [True, False])
def test_every_surface_says_the_history_is_shallow(tmp_path: Path, churn: bool):
    root = _shallow(tmp_path)
    flags = ["--churn"] if churn else []

    text = CliRunner().invoke(main, ["health", str(root), *flags]).output
    as_json = CliRunner().invoke(main, ["health", str(root), *flags, "--format", "json"])
    payload = run_health(root, churn=churn).model_dump()

    assert ("History is shallow" in text) is churn
    assert json.loads(as_json.stdout)["shallow_history"] is churn
    assert payload["shallow_history"] is churn
    assert any("History is shallow" in note for note in payload["notes"]) is churn


def test_a_full_clone_is_not_called_shallow(tmp_path: Path):
    _shallow(tmp_path)

    payload = run_health(tmp_path / "full", churn=True).model_dump()

    assert payload["shallow_history"] is False
    assert not any("History is shallow" in note for note in payload["notes"])
