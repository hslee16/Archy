"""A file name must not be able to write its own lines into archy's output."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.graph import build_graph
from archy.graph_discovery import SkippedFileWarning, is_unprintable_name


@pytest.mark.parametrize(
    "name",
    ["a\nb.py", "a\rb.py", "a\x1bb.py", "a\u2028b.py", "::error::x.py", "x##[error].py"],
)
def test_names_that_could_forge_a_line_are_unprintable(name: str) -> None:
    assert is_unprintable_name(name)


@pytest.mark.parametrize("name", ["a.py", "café.py", "with space.py", "a::b.py", "#[x].py"])
def test_ordinary_names_are_printable(name: str) -> None:
    assert not is_unprintable_name(name)


@pytest.mark.parametrize("inside_directory", [False, True])
def test_such_a_file_is_left_out_and_reported_escaped(
    tmp_path: Path, inside_directory: bool
) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "kept.py").write_text("")
    bad = "bad\n::error::forged"
    if inside_directory:
        (package / bad).mkdir()
        (package / bad / "__init__.py").write_text("")
    else:
        (package / f"{bad}.py").write_text("")

    with pytest.warns(SkippedFileWarning, match=r"bad\\n::error::forged"):
        graph = build_graph(tmp_path)

    assert sorted(graph.nodes) == ["pkg", "pkg.kept"]


@pytest.mark.parametrize("command", ["score", "cycles", "health", "check"])
def test_no_command_prints_the_forged_line(tmp_path: Path, command: str) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("")
    # Two modules in a cycle, so each command has a reason to name them.
    (package / "a.py").write_text("import pkg.b\n")
    (package / "b.py").write_text("import pkg.a\n")
    (package / "x\n::error::forged.py").write_text("import pkg.a\ndef f():\n    pass\n")
    (tmp_path / "archy.yaml").write_text("layers:\n  p: {modules: ['pkg.**']}\n")

    result = CliRunner().invoke(main, [command, str(tmp_path)])

    assert not any(line.startswith("::error") for line in result.output.splitlines())
