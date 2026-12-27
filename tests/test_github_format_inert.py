"""Text printed beside annotations must not read as a workflow command."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.cli_render_github import inert_text


@pytest.mark.parametrize(
    "line", ["::error::x", "   ::add-mask::x", "\t::stop-commands::x", "a ##[error]x"]
)
def test_inert_text_leaves_no_command(line: str) -> None:
    for text in (line, f"ok\n{line}", f"ok\r{line}"):
        for out in inert_text(text).split("\n"):
            assert not out.lstrip().startswith("::")
            assert "##[" not in out


def test_inert_text_keeps_ordinary_text() -> None:
    assert inert_text("a -> b: c::d\n\n# done\n") == "a -> b: c::d\n\n# done\n"


def test_check_github_format_does_not_echo_a_command_from_a_layer_name(tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "a.py").write_text("import pkg.b\n")
    (package / "b.py").write_text("")
    name = '"a\\n::error file=x::injected"'
    (tmp_path / "archy.yaml").write_text(
        f"layers:\n  {name}: {{modules: ['pkg.a']}}\n  b: {{modules: ['pkg.b']}}\n"
        f"forbid:\n  - {{from: {name}, to: b}}\n"
    )

    result = CliRunner().invoke(main, ["check", str(tmp_path), "--format", "github"])

    assert result.exit_code == 1, result.output
    commands = [line for line in result.output.splitlines() if line.lstrip().startswith("::")]
    assert commands, "the violation must still be annotated"
    assert not [line for line in commands if line.startswith("::error file=x")]
    assert "injected" in result.output
