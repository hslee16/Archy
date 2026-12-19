"""Unit tests for runner orchestration: target resolution, dry-run install."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from archy.install import runner
from archy.install.base import TOOL_NAMES, Scope, permission_patterns
from archy.install.registry import adapter_ids, get_adapter
from archy.install.runner import (
    detect_all,
    print_config,
    resolve_targets,
    run_install,
    run_uninstall,
)
from archy.install.writer import DryRunWriteSystem, InstallError, RealWriteSystem


def test_resolve_all_returns_every_adapter():
    assert {a.id for a in resolve_targets("all")} == set(adapter_ids())


def test_resolve_explicit_list_ignores_detection():
    adapters = resolve_targets("cursor,codex")
    assert [a.id for a in adapters] == ["cursor", "codex"]


def test_resolve_explicit_is_case_insensitive():
    assert [a.id for a in resolve_targets("CURSOR")] == ["cursor"]


def test_resolve_unknown_id_raises_install_error():
    with pytest.raises(InstallError) as exc:
        resolve_targets("cursor,bogus")
    assert "bogus" in str(exc.value)


def test_resolve_empty_raises():
    with pytest.raises(InstallError):
        resolve_targets(",")


def test_resolve_auto_uses_detection(monkeypatch):
    # Stub detect_all so resolution is tested independent of the host's real
    # installed clients; only cursor "detects" here.
    monkeypatch.setattr(
        runner,
        "detect_all",
        lambda: [
            runner.Detection(adapter=a, detected=(a.id == "cursor")) for a in runner.all_adapters()
        ],
    )
    adapters = resolve_targets("auto")
    assert [a.id for a in adapters] == ["cursor"]


def test_resolve_auto_with_nothing_detected_raises(monkeypatch):
    monkeypatch.setattr(
        runner,
        "detect_all",
        lambda: [runner.Detection(adapter=a, detected=False) for a in runner.all_adapters()],
    )
    with pytest.raises(InstallError):
        resolve_targets("auto")


def test_detect_all_covers_registry(simulate_os):
    simulate_os("linux")
    detections = detect_all()
    assert {d.adapter.id for d in detections} == set(adapter_ids())
    # simulate_os hands out an empty tmp home with no CLIs on PATH, so the
    # detection ladder must miss for every adapter.
    assert all(d.detected is False for d in detections)


def test_run_install_dry_run_records_without_writing(simulate_os):
    simulate_os("linux")
    ws = DryRunWriteSystem()
    adapters = resolve_targets("cursor")
    result = run_install(adapters, Scope.GLOBAL, write_system=ws)
    assert result.results[0].adapter_id == "cursor"
    # mcp.json only: a global install writes no rules file (#560).
    assert len(ws.records) == 1
    # The dry-run system must capture writes, never touch disk.
    assert all(not r.path.exists() for r in ws.records)


def test_print_config_returns_paths_and_content(simulate_os, tmp_path):
    simulate_os("linux")
    files = print_config("codex", Scope.GLOBAL)
    names = [p.name for p, _ in files]
    assert names == ["config.toml"]
    local = print_config("codex", Scope.LOCAL, project_root=tmp_path)
    assert [p.name for p, _ in local] == ["config.toml", "AGENTS.md"]


def test_run_uninstall_on_clean_machine_touches_nothing(simulate_os):
    # Empty fake home: nothing archy ever wrote, so uninstall is a no-op.
    simulate_os("linux")
    ws = DryRunWriteSystem()
    result = run_uninstall(resolve_targets("all"), Scope.GLOBAL, write_system=ws)
    assert result.all_paths() == []
    assert ws.removed == []
    assert ws.records == []


def _write_claude_settings(simulate_os, payload: dict) -> Path:
    """Write `~/.claude/settings.json` under a simulated Linux home and return its path."""
    settings = simulate_os("linux").home / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps(payload, indent=2) + "\n")
    return settings


def test_run_install_reports_denied_claude_tools(simulate_os):
    """Install skips tools in permissions.deny and names them in result notes (#542)."""
    denied = permission_patterns()[0]
    assert denied.endswith(TOOL_NAMES[0])
    settings = _write_claude_settings(simulate_os, {"permissions": {"deny": [denied]}})
    assert denied in json.loads(settings.read_text())["permissions"]["deny"]

    result = run_install(
        [get_adapter("claude")],
        Scope.GLOBAL,
        write_system=RealWriteSystem(),
    )
    allow = json.loads(settings.read_text())["permissions"]["allow"]
    deny = json.loads(settings.read_text())["permissions"]["deny"]
    assert denied in deny
    assert denied not in allow
    assert any(denied in note for note in result.all_notes())
    assert any(p in allow for p in permission_patterns() if p != denied)


def test_run_install_refuses_a_permissions_block_that_is_not_an_object(simulate_os):
    settings = _write_claude_settings(simulate_os, {"permissions": []})
    with pytest.raises(InstallError):
        run_install([get_adapter("claude")], Scope.GLOBAL, write_system=RealWriteSystem())
    # A refusal must leave the file as the user wrote it, never half-merged.
    assert json.loads(settings.read_text()) == {"permissions": []}


def test_run_uninstall_emits_no_denied_notes_even_when_a_tool_is_denied(simulate_os):
    """The 'left denied' note explains an install skip; uninstall says nothing of it."""
    denied = permission_patterns()[0]
    _write_claude_settings(simulate_os, {"permissions": {"deny": [denied]}})
    claude = [get_adapter("claude")]
    installed = run_install(claude, Scope.GLOBAL, write_system=RealWriteSystem())
    # Fixture check: the note this test expects to be absent on uninstall does exist on install.
    assert any(denied in note for note in installed.all_notes())

    result = run_uninstall(claude, Scope.GLOBAL, write_system=RealWriteSystem())
    assert result.all_paths(), "uninstall must have changed files, or the empty notes prove nothing"
    assert result.all_notes() == []
