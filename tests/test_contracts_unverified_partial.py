"""Unverified wording when only part of the graph is unlayered (#2205)."""

from __future__ import annotations

from pathlib import Path

from archy.mcp_runs_brief import archy_brief
from archy.mcp_runs_check import run_check


def _partial_project(tmp_path: Path) -> Path:
    """One unlayered package imports a layered module; the rest is layered."""
    root = tmp_path / "p"
    for directory in ("pkg", "pkg/a", "pkg/b"):
        (root / directory).mkdir(parents=True)
        (root / directory / "__init__.py").write_text("")
    (root / "pkg" / "__init__.py").write_text("from pkg.a import x\n")
    (root / "pkg" / "a" / "x.py").write_text("from pkg.b import y\n")
    (root / "pkg" / "b" / "y.py").write_text("Z = 1\n")
    (root / "archy.yaml").write_text(
        "layers:\n"
        "  ui: {modules: [pkg.a.**]}\n"
        "  core: {modules: [pkg.b.**]}\n"
        "forbid:\n"
        "  - {from: core, to: ui}\n"
    )
    return root


def _empty_init_project(tmp_path: Path) -> Path:
    """Config patterns match an empty __init__.py and govern no edge."""
    root = tmp_path / "d"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "b.py").write_text("X = 1\n")
    (root / "archy.yaml").write_text(
        "layers:\n"
        "  ui: {modules: [pkg]}\n"
        "  core: {modules: [pkg.b]}\n"
        "forbid:\n"
        "  - {from: core, to: ui}\n"
    )
    return root


def test_one_unlayered_module_reports_unread_edges_not_too_little(tmp_path: Path):
    root = _partial_project(tmp_path)
    check = run_check(root, config_path=None).model_dump()
    brief = archy_brief(str(root)).model_dump()
    for reason in (check["transitive_unverified_reason"], brief["transitive_unverified_reason"]):
        assert reason is not None
        assert "too little" not in reason
        assert "1 internal edge is read by no rule" in reason


def test_empty_init_only_config_keeps_too_little_wording(tmp_path: Path):
    root = _empty_init_project(tmp_path)
    reason = run_check(root, config_path=None).model_dump()["transitive_unverified_reason"]
    assert reason is not None
    assert "too little" in reason
