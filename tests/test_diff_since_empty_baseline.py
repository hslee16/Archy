"""`diff --since` a ref where the folder had no module takes no score delta (#1240)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_runs import run_diff
from tests.git_helpers import git, init_git_repo


@pytest.fixture
def new_folder(tmp_path: Path) -> Path:
    """`svc/`, with a cycle in it, does not exist at HEAD."""
    init_git_repo(tmp_path)
    (tmp_path / "README").write_text("")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "base")
    svc = tmp_path / "svc"
    svc.mkdir()
    (svc / "__init__.py").write_text("")
    (svc / "a.py").write_text("from svc import b\n")
    (svc / "b.py").write_text("from svc import a\n")
    return svc


def test_every_surface_says_the_baseline_was_empty(new_folder: Path):
    runner = CliRunner()
    args = ["diff", str(new_folder), "--since", "HEAD"]

    text = runner.invoke(main, args).output
    as_json = runner.invoke(main, [*args, "--format", "json"]).output
    payload = run_diff(new_folder, since="HEAD").model_dump()

    assert "# score deltas: not available (the baseline has no Python module)" in text
    assert "dropped" not in text and "overall" not in text
    assert "# summary: baseline has no Python module; cycles +1/-0" in text
    assert '"baseline_empty": true' in as_json and '"score_delta": null' in as_json
    assert payload["baseline_empty"] is True and payload["score_delta"] is None


def test_strict_names_the_ref_as_empty(new_folder: Path):
    result = CliRunner().invoke(main, ["diff", str(new_folder), "--since", "HEAD", "--strict"])
    payload = run_diff(new_folder, since="HEAD", strict=True).model_dump()

    reason = "no Python module in the project folder at 'HEAD'"
    assert result.exit_code == 1, result.output
    assert reason in result.output
    assert "written before" not in result.output
    assert payload["strict"]["refused"].startswith(reason)


def test_the_refusal_still_counts_the_rules_there_are(new_folder: Path):
    (new_folder / "archy.yaml").write_text(
        "layers:\n  a: {modules: [svc.a]}\n  b: {modules: [svc.b]}\nforbid:\n  - {from: a, to: b}\n"
    )

    strict = run_diff(new_folder, since="HEAD", strict=True).model_dump()["strict"]

    assert strict["refused"] is not None
    assert strict["forbid_rules"] == 1
    assert "no archy.yaml" not in (strict["layers_not_checked"] or "")


def test_a_baseline_with_modules_still_has_its_delta(new_folder: Path):
    git(new_folder, "add", "-A")
    git(new_folder, "commit", "-qm", "svc")

    payload = run_diff(new_folder, since="HEAD").model_dump()

    assert payload["baseline_empty"] is False
    assert payload["score_delta"] is not None
