"""`diff --since` judges the ref with today's rules (#1236)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.diff import take_snapshot
from archy.graph import build_graph
from archy.mcp_runs import run_diff
from tests.git_helpers import git, init_git_repo

_LAYERS = "layers:\n  db: {modules: [app.db.**]}\n  ui: {modules: [app.ui.**]}\n"
_FORBID = _LAYERS + "forbid:\n  - {from: db, to: ui}\n"


def _repo(root: Path, config_at_ref: str | None) -> Path:
    for name in ("app", "app/db", "app/ui"):
        (root / name).mkdir()
        (root / name / "__init__.py").write_text("")
    (root / "app" / "ui" / "view.py").write_text("")
    (root / "app" / "db" / "model.py").write_text("import app.ui.view\n")
    if config_at_ref is not None:
        (root / "archy.yaml").write_text(config_at_ref)
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    (root / "archy.yaml").write_text(_FORBID)
    return root


def _snapshot(root: Path):
    return take_snapshot(build_graph(root), config_path=root / "archy.yaml")


def _strict(root: Path):
    return CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD", "--strict"])


@pytest.mark.parametrize("config_at_ref", [None, _LAYERS], ids=["no-config", "no-forbid"])
def test_a_rule_newer_than_the_ref_carries_the_import_the_ref_had(
    tmp_path: Path, config_at_ref: str | None
):
    root = _repo(tmp_path, config_at_ref)

    result = _strict(root)
    payload = run_diff(root, since="HEAD", strict=True).model_dump()

    assert result.exit_code == 0, result.output
    assert "1 violation(s) carried from HEAD" in result.output
    assert "fingerprint" not in result.output
    assert payload["strict"]["passed"] is True
    assert payload["strict"]["carried_violations"] == 1
    assert payload["violations"]["added"] == ()


def test_an_import_added_after_the_ref_still_fails(tmp_path: Path):
    root = _repo(tmp_path, None)
    (root / "app" / "db" / "other.py").write_text("import app.ui.view\n")

    result = _strict(root)

    assert result.exit_code == 1, result.output
    assert "app.db.other -> app.ui.view" in result.output
    assert "app.db.model -> app.ui.view" not in result.output


def test_dropping_a_rule_the_ref_had_still_fails(tmp_path: Path):
    root = _repo(tmp_path, _FORBID)
    (root / "archy.yaml").write_text(_LAYERS)

    result = _strict(root)

    assert result.exit_code == 1, result.output
    assert "no longer cover 1 baseline violation(s)" in result.output


def test_sdp_enabled_after_the_ref_carries_what_the_ref_had(tmp_path: Path):
    """`a` has two dependents and one import (I = 1/3) and imports `b`, which has one
    dependent and three imports (I = 3/4): one SDP violation, at the ref and now."""
    (tmp_path / "p").mkdir()
    imports = {"u": "p.a", "v": "p.a", "a": "p.b", "c": "", "d": "", "e": ""}
    for name, target in imports.items():
        (tmp_path / "p" / f"{name}.py").write_text(f"import {target}\n" if target else "")
    (tmp_path / "p" / "b.py").write_text("import p.c\nimport p.d\nimport p.e\n")
    (tmp_path / "p" / "__init__.py").write_text("")
    layers = "layers:\n  p: {modules: [p.**]}\n"
    (tmp_path / "archy.yaml").write_text(layers)
    init_git_repo(tmp_path)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "base")
    (tmp_path / "archy.yaml").write_text(layers + "sdp: {enabled: true}\n")

    payload = run_diff(tmp_path, since="HEAD", strict=True).model_dump()

    assert payload["sdp_violations"]["added"] == ()
    assert payload["sdp_violations"]["resolved"] == ()
    assert payload["strict"]["passed"] is True
    # The fixture really has the violation: with no ref baseline it would be reported.
    assert [(v.source, v.target) for v in _snapshot(tmp_path).sdp_violations] == [("p.a", "p.b")]


_REQUIRED = _LAYERS + "required:\n  - {source: app.db.**, must_reach: %s}\n"


@pytest.mark.parametrize("target", ["app.nothing", "app.ui.view"], ids=["typo", "real"])
def test_a_new_required_rule_dead_at_the_ref_is_not_carried(tmp_path: Path, target: str):
    """`app.db.new` does not exist at the ref, so the rule could not fire there."""
    root = _repo(tmp_path, _LAYERS)
    git(root, "rm", "-q", "app/db/model.py", "app/db/__init__.py")
    git(root, "commit", "-qm", "no db yet")
    (root / "app" / "db").mkdir(exist_ok=True)
    (root / "app" / "db" / "__init__.py").write_text("")
    (root / "app" / "db" / "new.py").write_text("")
    (root / "archy.yaml").write_text(_REQUIRED % target)

    result = _strict(root)
    reach = run_diff(root, since="HEAD").model_dump()["required_violations"]

    assert result.exit_code == 1, result.output
    assert reach["resolved"] == ()


def test_a_renamed_layer_is_reported_as_added_and_resolved(tmp_path: Path):
    root = _repo(tmp_path, _FORBID)
    (root / "archy.yaml").write_text(_FORBID.replace("ui:", "web:").replace("to: ui", "to: web"))

    violations = run_diff(root, since="HEAD").model_dump()["violations"]

    assert [v["rule"] for v in violations["added"]] != []
    assert len(violations["resolved"]) == 1


def test_todays_rules_that_do_not_fit_the_ref_fall_back_to_its_own(tmp_path: Path):
    """`app.db.model` matches both of today's layers; it is gone from the working tree."""
    root = _repo(tmp_path, _LAYERS)
    (root / "app" / "db" / "model.py").unlink()
    (root / "archy.yaml").write_text(_LAYERS + "  models: {modules: ['**.model']}\n")

    with pytest.warns(UserWarning, match="only its own rules judged it"):
        payload = run_diff(root, since="HEAD", strict=True).model_dump()

    assert payload["strict"]["passed"] is True


def test_a_new_required_rule_the_ref_already_failed_is_carried(tmp_path: Path):
    """`app.ui.view` imports nothing, at the ref and now."""
    root = _repo(tmp_path, _LAYERS)
    rule = "required:\n  - {source: app.ui.view, must_reach: app.db.**}\n"
    (root / "archy.yaml").write_text(_LAYERS + rule)

    result = _strict(root)
    payload = run_diff(root, since="HEAD", strict=True).model_dump()

    assert result.exit_code == 0, result.output
    assert payload["required_violations"]["added"] == ()
    # The rule does fail here: without the ref's row it would be new.
    assert [v.module for v in _snapshot(root).required_violations] == ["app.ui.view"]


def test_an_sdp_violation_both_rule_sets_report_resolves_once(tmp_path: Path):
    """The same fixture as above with `sdp` on at the ref too, then `a` stops importing `b`."""
    (tmp_path / "p").mkdir()
    imports = {"u": "p.a", "v": "p.a", "a": "p.b", "c": "", "d": "", "e": ""}
    for name, target in imports.items():
        (tmp_path / "p" / f"{name}.py").write_text(f"import {target}\n" if target else "")
    (tmp_path / "p" / "b.py").write_text("import p.c\nimport p.d\nimport p.e\n")
    (tmp_path / "p" / "__init__.py").write_text("")
    (tmp_path / "archy.yaml").write_text("layers:\n  p: {modules: [p.**]}\nsdp: {enabled: true}\n")
    init_git_repo(tmp_path)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "base")
    (tmp_path / "p" / "a.py").write_text("")

    payload = run_diff(tmp_path, since="HEAD").model_dump()

    assert len(payload["sdp_violations"]["resolved"]) == 1


@pytest.mark.parametrize(
    "today",
    [["app.**"], ["app.ui.*", "app.ui.**"]],
    ids=["broadened", "overlapping"],
)
def test_a_wider_required_rule_carries_the_failures_the_ref_had(tmp_path: Path, today: list[str]):
    """`app.ui.view` imports nothing, so it fails every one of these rules."""

    def config(sources: list[str]) -> str:
        rules = "".join(f"  - {{source: '{s}', must_reach: app.db.**}}\n" for s in sources)
        return _LAYERS + "required:\n" + rules

    root = _repo(tmp_path, config(["app.ui.*"]))
    (root / "archy.yaml").write_text(config(today))

    added = run_diff(root, since="HEAD").model_dump()["required_violations"]["added"]

    assert [v for v in added if v["module"] == "app.ui.view"] == []
