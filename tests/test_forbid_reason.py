"""A `forbid` rule's `reason` reaches every place its violation is reported (#1551)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.layers import LayerConfigError, load_config
from archy.mcp_runs import run_check, run_diff, run_snapshot
from tests.git_helpers import git, init_git_repo

WHY = "db code must run without a screen"
_LAYERS = "layers:\n  db: {modules: [app.db.**]}\n  ui: {modules: [app.ui.**]}\n"


def _rules(reason: str | None) -> str:
    extra = f", reason: {reason}" if reason else ""
    return f"{_LAYERS}forbid:\n  - {{from: db, to: ui{extra}}}\n"


def _project(root: Path, *, reason: str | None = WHY, violating: bool = True) -> Path:
    for name in ("app", "app/db", "app/ui"):
        (root / name).mkdir()
        (root / name / "__init__.py").write_text("")
    (root / "app" / "ui" / "view.py").write_text("")
    (root / "app" / "db" / "model.py").write_text("import app.ui.view\n" if violating else "")
    (root / "archy.yaml").write_text(_rules(reason))
    return root


def _commit(root: Path) -> None:
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")


def _run(*args: str) -> str:
    return CliRunner().invoke(main, list(args)).output


def test_check_says_why(tmp_path: Path):
    assert f"reason: {WHY}" in _run("check", str(_project(tmp_path)))


def test_the_github_annotation_itself_says_why(tmp_path: Path):
    output = _run("check", str(_project(tmp_path)), "--format", "github")

    [annotation] = [line for line in output.splitlines() if line.startswith("::error")]
    assert WHY in annotation


def _new_violation(root: Path) -> Path:
    _project(root, violating=False)
    _commit(root)
    (root / "app" / "db" / "model.py").write_text("import app.ui.view\n")
    return root


def test_the_plain_diff_and_its_summary_say_why(tmp_path: Path):
    root = _new_violation(tmp_path)

    text = _run("diff", str(root), "--since", "HEAD")
    summary = run_diff(root, since="HEAD").model_dump()["summary"]

    assert f"(db -> ui; reason: {WHY})" in text
    assert any(WHY in item["prompt"] for item in summary["top_regressions"])


def test_simulate_says_why(tmp_path: Path):
    root = _project(tmp_path, violating=False)

    output = _run("simulate", str(root), "--add", "app.db.model:app.ui.view")

    assert f"(db -> ui; reason: {WHY})" in output


def test_the_markdown_comparison_says_why(tmp_path: Path):
    root = _new_violation(tmp_path)

    output = _run("score", str(root), "--compare-to", "HEAD", "--format", "markdown")

    assert f"(rule `db -> ui`: `{WHY}`)" in output


def test_a_multi_line_reason_is_read_as_one_line(tmp_path: Path):
    (tmp_path / "archy.yaml").write_text(
        f"{_LAYERS}forbid:\n  - from: db\n    to: ui\n    reason: |\n      two\n      lines\n"
    )

    [rule] = load_config(tmp_path / "archy.yaml").forbid

    assert rule.reason == "two lines"


def test_check_json_and_mcp_carry_the_reason(tmp_path: Path):
    root = _project(tmp_path)

    cli = json.loads(_run("check", str(root), "--format", "json"))
    payload = run_check(root, config_path=None).model_dump()

    assert cli["violations"][0]["rule"]["reason"] == WHY
    assert payload["violations"][0]["rule"]["reason"] == WHY


def test_the_briefing_states_the_reason_before_any_violation(tmp_path: Path):
    root = _project(tmp_path, violating=False)

    payload = run_snapshot(root).model_dump()

    assert payload["invariant_brief"]["forbidden_edges"][0]["reason"] == WHY


def test_a_new_violation_in_a_diff_says_why(tmp_path: Path):
    root = _project(tmp_path, violating=False)
    _commit(root)
    (root / "app" / "db" / "model.py").write_text("import app.ui.view\n")

    text = _run("diff", str(root), "--since", "HEAD", "--strict")
    report = json.loads(_run("diff", str(root), "--since", "HEAD", "--format", "json"))
    payload = run_diff(root, since="HEAD", strict=True).model_dump()

    assert f"reason: {WHY}" in text
    assert report["violations"]["added"][0]["rule"]["reason"] == WHY
    assert payload["violations"]["added"][0]["rule"]["reason"] == WHY


@pytest.mark.parametrize("after", ["another reason", None], ids=["edited", "removed"])
def test_a_reason_only_edit_is_not_a_weakening(tmp_path: Path, after: str | None):
    root = _project(tmp_path, violating=False)
    _commit(root)
    (root / "archy.yaml").write_text(_rules(after))

    result = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD", "--strict"])

    assert result.exit_code == 0, result.output


def test_a_snapshot_of_a_rule_without_a_reason_has_no_reason_key(tmp_path: Path):
    root = _project(tmp_path, reason=None)
    out = tmp_path / "baseline.json"

    _run("snapshot", str(root), "--findings-only", "--out", str(out))

    assert json.loads(out.read_text())["violations"][0]["rule"] == {"from": "db", "to": "ui"}


def test_a_snapshot_keeps_the_reason_it_saw(tmp_path: Path):
    root = _project(tmp_path)
    out = tmp_path / "baseline.json"

    _run("snapshot", str(root), "--findings-only", "--out", str(out))
    (root / "app" / "db" / "model.py").write_text("")
    report = json.loads(_run("diff", str(root), "--baseline", str(out), "--format", "json"))

    assert report["violations"]["resolved"][0]["rule"]["reason"] == WHY


def test_a_reason_that_is_not_text_is_refused(tmp_path: Path):
    (tmp_path / "archy.yaml").write_text(_rules("[1, 2]"))

    with pytest.raises(LayerConfigError, match="forbid `reason` must be a string"):
        load_config(tmp_path / "archy.yaml")
