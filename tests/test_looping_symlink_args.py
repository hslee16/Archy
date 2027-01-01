"""Naming a symlink that loops is a refusal, not a traceback (#1946)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main


def _project(root: Path) -> Path:
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "ok.py").write_text("")
    (root / "pkg" / "m.py").symlink_to("m.py")
    (root / "pkg" / "loop").symlink_to("loop")
    return root


@pytest.mark.parametrize("name", ["pkg/m.py", "pkg/loop/x.py"])
@pytest.mark.parametrize("command", ["impact", "affected", "stdin"])
def test_a_looping_link_is_reported_unresolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, name: str
):
    project = str(_project(tmp_path))
    monkeypatch.chdir(tmp_path)
    args, stdin = {
        "impact": (["impact", project, "--file", name], None),
        "affected": (["affected", project, name], None),
        "stdin": (["affected", project, "--stdin"], f"{name}\n"),
    }[command]

    result = CliRunner().invoke(main, args, input=stdin)

    assert isinstance(result.exception, SystemExit | None), result.exception
    assert name in result.output
    assert "deleted" not in result.output.lower(), result.output


@pytest.mark.parametrize("name", ["pkg/m.py", "pkg/loop/x.py"])
def test_run_all_globs_do_not_follow_a_loop_into_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
):
    project = _project(tmp_path)
    (project / "archy.yaml").write_text(
        "layers:\n  pkg: {modules: ['pkg.**']}\naffected:\n  run_all_when_changed: ['*.toml']\n"
    )
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(main, ["affected", str(project), name])

    assert isinstance(result.exception, SystemExit | None), result.exception


@pytest.mark.parametrize("name", ["pkg/m.py", "pkg/loop/x.py"])
def test_simulate_refuses_a_looping_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
):
    project = str(_project(tmp_path))
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(main, ["simulate", project, "--add", f"{name}:pkg.ok"])

    assert isinstance(result.exception, SystemExit | None), result.exception
    assert name in result.output


@pytest.mark.parametrize("name", ["m/pkg/m.py", "m/pkg/loop/x.py"])
def test_a_workspace_owner_lookup_survives_a_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
):
    (tmp_path / "pyproject.toml").write_text('[tool.uv.workspace]\nmembers = ["m"]\n')
    (tmp_path / "m").mkdir()
    _project(tmp_path / "m")
    (tmp_path / "m" / "pyproject.toml").write_text('[project]\nname = "m"\n')
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(main, ["affected", str(tmp_path), name])

    assert isinstance(result.exception, SystemExit | None), result.exception


@pytest.mark.parametrize("source", ["pkg/m.py", "pkg/loop", "pkg/loop/x.py"])
def test_simulate_move_refuses_a_looping_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str
):
    project = str(_project(tmp_path))
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(main, ["simulate", project, "--move", f"{source}:pkg.c"])

    assert isinstance(result.exception, SystemExit | None), result.exception
    assert result.exit_code != 0, result.output


@pytest.mark.parametrize("target", ["pkg.m", "pkg.loop.x", "pkg.data.x"])
def test_simulate_move_refuses_a_destination_the_disk_holds(tmp_path: Path, target: str):
    project = _project(tmp_path)
    (project / "pkg" / "data").write_text("")  # not a module, still not a directory

    result = CliRunner().invoke(main, ["simulate", str(project), "--move", f"pkg.ok:{target}"])

    assert isinstance(result.exception, SystemExit), result.exception
    assert "already exists on disk" in result.output
