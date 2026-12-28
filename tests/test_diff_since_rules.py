"""`diff --since` judges the ref with today's rules (#1236)."""

from __future__ import annotations

import json
import sys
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


def _legacy_cycle(root: Path, config_at_ref: str | None) -> Path:
    """A committed tree whose only cycle is under `pkg/legacy/`."""
    (root / "pkg" / "legacy").mkdir(parents=True)
    for rel, text in {
        "__init__.py": "",
        "a.py": "x = 1\n",
        "legacy/__init__.py": "",
        "legacy/m.py": "from pkg.legacy import n\n",
        "legacy/n.py": "from pkg.legacy import m\n",
    }.items():
        (root / "pkg" / rel).write_text(text)
    if config_at_ref is not None:
        (root / "archy.yaml").write_text(config_at_ref)
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    return root


def _strict_surfaces(root: Path):
    """The CLI text run, and `strict` from the CLI JSON and the MCP payload."""
    raw = CliRunner().invoke(
        main, ["diff", str(root), "--since", "HEAD", "--strict", "--format", "json"]
    )
    mcp = run_diff(root, since="HEAD", strict=True).model_dump()["strict"]
    return _strict(root), json.loads(raw.output)["strict"], mcp


@pytest.mark.parametrize("config_at_ref", [None, "exclude: []\n"], ids=["no-config", "empty"])
@pytest.mark.parametrize("folder", [".", "pkg"], ids=["at-path", "above-path"])
def test_an_exclude_added_since_the_ref_fails(
    tmp_path: Path, config_at_ref: str | None, folder: str
):
    """A ref with no archy.yaml excluded nothing, as `exclude: []` says it did (#1920)."""
    root = _legacy_cycle(tmp_path, config_at_ref)
    assert "1 cycle(s)" in _strict(root / folder).output, "the cycle is there until it is excluded"
    (root / "archy.yaml").write_text("exclude: [legacy]\n")

    text, cli, mcp = _strict_surfaces(root / folder)

    assert text.exit_code == 1, text.output
    assert "exclude legacy added since HEAD" in text.output
    for strict in (cli, mcp):
        assert strict["passed"] is False
        assert [f["detail"] for f in strict["findings"]] == ["exclude legacy added since HEAD"]


def test_a_first_config_that_excludes_nothing_passes(tmp_path: Path):
    root = _legacy_cycle(tmp_path, None)
    (root / "archy.yaml").write_text(
        "layers:\n  a: {modules: [pkg.a]}\n  old: {modules: [pkg.legacy.**]}\n"
        "forbid:\n  - {from: a, to: old}\nroots: [pkg/legacy]\n"
    )

    text, cli, mcp = _strict_surfaces(root)

    assert text.exit_code == 0, text.output
    assert cli["passed"] is mcp["passed"] is True


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
@pytest.mark.parametrize("folder", [".", "pkg"], ids=["at-path", "above-path"])
@pytest.mark.parametrize("missing", ["gitignored", "export-ignore", "submodule"])
def test_a_linked_config_whose_target_the_ref_lacks_is_not_new(
    tmp_path: Path, missing: str, folder: str
):
    """The ref's checkout holds the link alone: what it excluded is unknown, not nothing."""
    root = _legacy_cycle(tmp_path, None)
    target = root / "conf" / "base.yaml"
    target.parent.mkdir()
    target.write_text("exclude: [legacy]\n")
    if missing == "gitignored":
        (root / ".gitignore").write_text("conf/\n")
    elif missing == "export-ignore":
        (root / ".gitattributes").write_text("conf export-ignore\n")
    else:
        init_git_repo(target.parent)
        git(target.parent, "add", "-A")
        git(target.parent, "commit", "-qm", "conf")
    (root / "archy.yaml").symlink_to("conf/base.yaml")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "link")
    clean = _strict(root / folder)
    target.write_text("# edited\nexclude: [legacy]\n")
    edited = _strict(root / folder)

    assert clean.exit_code == 0, clean.output
    assert edited.exit_code == 0, edited.output


def test_a_config_only_the_checkout_lacks_is_not_new(tmp_path: Path):
    """An ignored archy.yaml is copied beside the ref's files, but not one under `build/`."""
    root = _legacy_cycle(tmp_path, None)
    (root / "build").mkdir()
    git(root, "mv", "pkg", "build/pkg")
    (root / ".gitignore").write_text("archy.yaml\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "move")
    (root / "build" / "archy.yaml").write_text("exclude: [legacy]\n")

    result = _strict(root / "build")

    assert result.exit_code == 0, result.output


def test_a_config_above_the_repository_is_not_new_since_the_ref(tmp_path: Path):
    """git never had that file, so the ref cannot show whether its `exclude:` is new."""
    (tmp_path / "repo").mkdir()
    root = _legacy_cycle(tmp_path / "repo", None)
    (tmp_path / "archy.yaml").write_text("exclude: [legacy]\n")

    text, cli, mcp = _strict_surfaces(root)

    assert text.exit_code == 0, text.output
    for strict in (cli, mcp):
        assert strict["passed"] is True
        assert strict["rules_hint"] is None
