"""A project-local install or uninstall does not follow a link out of the project."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.install import Scope, all_adapters, run_install
from archy.install.writer import InstallError

_LOCAL_TARGETS = sorted(
    {
        (adapter.id, action.path.relative_to("/project").as_posix())
        for adapter in all_adapters()
        for action in adapter.plan(Scope.LOCAL, project_root=Path("/project"))
        # A linked permission record is already left unread and unwritten.
        if action.path.is_relative_to("/project") and action.kind != "permissions-record"
    }
)

# Content each kind of target would accept, so only the link can be the refusal.
_OUTSIDE = {".json": "{}\n", ".jsonc": "{}\n"}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    root = tmp_path / "proj"
    root.mkdir()
    return root


def _link_outside(project: Path, relative: str) -> Path:
    target = project / relative
    outside = project.parent / f"outside{target.suffix}"
    outside.write_text(_OUTSIDE.get(target.suffix, "notes\n"))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(outside)
    return outside


def _invoke(project: Path, adapter_id: str, *command: str):
    return CliRunner().invoke(
        main,
        [*command, "--location", "local", "--project-root", str(project), "--target", adapter_id],
    )


def test_local_targets_were_found() -> None:
    names = {relative for _, relative in _LOCAL_TARGETS}
    assert {".mcp.json", ".claude/settings.json", "CLAUDE.md", "AGENTS.md"} <= names


@pytest.mark.parametrize(("adapter_id", "relative"), _LOCAL_TARGETS)
@pytest.mark.parametrize(
    "command", [("install", "--yes"), ("uninstall", "--yes"), ("uninstall", "--dry-run")]
)
def test_link_out_of_the_project_is_refused(
    project: Path, adapter_id: str, relative: str, command: tuple[str, ...]
) -> None:
    outside = _link_outside(project, relative)
    before = outside.read_bytes()

    result = _invoke(project, adapter_id, *command)

    assert result.exit_code != 0, result.output
    assert f"resolves to {outside.resolve()}, outside the project" in result.output
    assert outside.read_bytes() == before
    assert [p for p in project.rglob("*") if p.is_file() and not p.is_symlink()] == []


def test_linked_parent_directory_is_refused(project: Path) -> None:
    elsewhere = project.parent / "elsewhere"
    elsewhere.mkdir()
    (project / ".claude").symlink_to(elsewhere, target_is_directory=True)

    result = _invoke(project, "claude", "install", "--yes")

    assert result.exit_code != 0, result.output
    assert f"resolves to {elsewhere.resolve()}" in result.output
    assert list(elsewhere.iterdir()) == []


def test_preview_is_refused(project: Path) -> None:
    outside = _link_outside(project, ".mcp.json")

    result = _invoke(project, "claude", "install", "--print-config", "claude")

    assert result.exit_code != 0, result.output
    assert f"resolves to {outside.resolve()}" in result.output


def test_one_bad_link_stops_every_client(project: Path) -> None:
    _link_outside(project, "AGENTS.md")

    with pytest.raises(InstallError, match="outside the project"):
        run_install(list(all_adapters()), Scope.LOCAL, project_root=project)

    assert [p for p in project.rglob("*") if p.is_file() and not p.is_symlink()] == []


def test_link_that_stays_in_the_project_is_followed(project: Path) -> None:
    (project / "AGENTS.md").write_text("notes\n")
    (project / "CLAUDE.md").symlink_to("AGENTS.md")

    result = _invoke(project, "claude", "install", "--yes")

    assert result.exit_code == 0, result.output
    assert (project / "CLAUDE.md").is_symlink()
    assert "archy" in (project / "AGENTS.md").read_text()


def test_global_scope_still_writes_through_a_link(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = project.parent / "home"
    (home / ".claude").mkdir(parents=True)
    dotfile = project.parent / "dotfiles.json"
    dotfile.write_text("{}\n")
    (home / ".claude.json").symlink_to(dotfile)
    # Run from home, so the global file is also a path inside the working directory.
    monkeypatch.chdir(home)

    result = CliRunner().invoke(main, ["install", "--target", "claude", "--yes"])

    assert result.exit_code == 0, result.output
    assert "archy" in dotfile.read_text()
