"""Keep identical CLI path declarations in the shared decorator (#826)."""

from __future__ import annotations

import ast
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

_PACKAGE = Path(__file__).resolve().parents[1] / "src" / "archy"


def _is_inline_path_argument(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call) or ast.unparse(node.func) != "click.argument":
        return False
    if [ast.dump(arg) for arg in node.args] != [ast.dump(ast.Constant("path"))]:
        return False
    keywords = {kw.arg: kw.value for kw in node.keywords}
    if keywords.keys() != {"type", "default"}:
        return False
    path_type = keywords["type"]
    if not isinstance(path_type, ast.Call) or ast.unparse(path_type.func) != "click.Path":
        return False
    return (
        ast.dump(keywords["default"]) == ast.dump(ast.Constant("."))
        and not path_type.args
        and {kw.arg: ast.dump(kw.value) for kw in path_type.keywords}
        == {
            "exists": ast.dump(ast.Constant(True)),
            "file_okay": ast.dump(ast.Constant(False)),
            "path_type": ast.dump(ast.Name(id="Path", ctx=ast.Load())),
        }
    )


def test_path_argument_declarations_use_shared_helper() -> None:
    files = sorted(_PACKAGE.glob("cli_*.py"))
    assert len(files) > 10, "CLI module discovery must not pass vacuously"
    duplicates = []
    shared = []
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        allowed = {
            id(node)
            for function in tree.body
            if path.name == "cli_app.py"
            and isinstance(function, ast.FunctionDef)
            and function.name == "path_argument"
            for node in ast.walk(function)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _is_inline_path_argument(node):
                location = f"{path.name}:{node.lineno}"
                (shared if id(node) in allowed else duplicates).append(location)
    assert not duplicates, f"Use path_argument() instead of inline declarations: {duplicates}"
    assert len(shared) == 1, f"Expected one shared path declaration: {shared}"


@pytest.mark.parametrize(
    ("source", "matches"),
    [
        (
            'click.argument("path", type=click.Path(exists=True, file_okay=False, path_type=Path), '
            'default=".")',
            True,
        ),
        (
            'click.argument("path", default=".", '
            "type=click.Path(path_type=Path, file_okay=False, exists=True))",
            True,
        ),
        (
            'click.argument("path", type=click.Path(exists=True, file_okay=True, path_type=Path), '
            'default=".")',
            False,
        ),
        (
            'click.argument("path", type=click.Path(exists=True, file_okay=False, path_type=Path), '
            'default="src")',
            False,
        ),
        (
            'click.argument("files", '
            "type=click.Path(exists=True, file_okay=False, path_type=Path), "
            'default=".")',
            False,
        ),
    ],
)
def test_inline_path_detector(source: str, matches: bool) -> None:
    assert _is_inline_path_argument(ast.parse(source, mode="eval").body) is matches


@pytest.mark.parametrize("choices", [("text", "json"), ("json", "dot", "text")])
def test_shared_options_preserve_click_parsing(tmp_path: Path, choices: tuple[str, ...]) -> None:
    from archy.cli_app import format_option, path_argument

    @click.command()
    @path_argument()
    @click.option("--other", default="kept", help="Another option.")
    @format_option(choices=choices, help="Command-specific format help.")
    def command(path: Path, other: str, fmt: str) -> None:
        assert isinstance(path, Path)
        click.echo(f"{path}|{other}|{fmt}")

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        default = runner.invoke(command, [])
        assert (default.exit_code, default.output) == (0, ".|kept|text\n")
        for choice in choices:
            explicit = runner.invoke(command, [".", "--other", "value", "--format", choice])
            assert (explicit.exit_code, explicit.output) == (0, f".|value|{choice}\n")
        Path("file.py").touch()
        assert runner.invoke(command, ["file.py"]).exit_code == 2
        assert runner.invoke(command, ["absent"]).exit_code == 2
        assert runner.invoke(command, ["--format", "invalid"]).exit_code == 2

    assert [param.name for param in command.params] == ["path", "other", "fmt"]
    help_result = runner.invoke(command, ["--help"])
    assert help_result.exit_code == 0
    assert f"--format [{'|'.join(choices)}]" in help_result.output
    assert "Command-specific format help." in help_result.output
