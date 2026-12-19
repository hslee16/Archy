"""`transitive_unverified_reason` stays quiet beside a concrete violation (#808)."""

from __future__ import annotations

from pathlib import Path

from archy.mcp_payloads import CheckPayload
from archy.mcp_runs_check import run_check


def _project(root: Path, *, violating: bool) -> Path:
    """core -> ui is forbidden; `app/other.py` is under the root but in no layer."""
    for layer in ("ui", "core"):
        (root / "app" / layer).mkdir(parents=True)
        (root / "app" / layer / "__init__.py").write_text("")
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "ui" / "x.py").write_text("X = 1\n")
    (root / "app" / "core" / "y.py").write_text(
        "from app.ui import x\n" if violating else "Y = 1\n"
    )
    (root / "app" / "other.py").write_text("Z = 1\n")
    (root / "archy.yaml").write_text(
        "layers:\n  ui: {modules: [app.ui.**]}\n  core: {modules: [app.core.**]}\n"
        "forbid:\n  - {from: core, to: ui}\n"
    )
    return root


def _checked(root: Path) -> dict:
    payload = run_check(root, config_path=None)
    assert isinstance(payload, CheckPayload)
    return payload.model_dump()


def test_a_concrete_violation_suppresses_the_unverified_hint(tmp_path: Path):
    dumped = _checked(_project(tmp_path, violating=True))
    assert len(dumped["violations"]) == 1  # the fixture reaches the suppression
    assert dumped["coverage"]["unlayered_modules"]  # and would otherwise say "unverified"
    assert dumped["transitive_unverified_reason"] is None


def test_the_same_project_without_the_violation_does_say_unverified(tmp_path: Path):
    """Control: the reason is not simply always absent."""
    dumped = _checked(_project(tmp_path, violating=False))
    assert dumped["violations"] == ()
    assert dumped["coverage"]["unlayered_modules"]
    assert dumped["transitive_unverified_reason"]
