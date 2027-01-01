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
