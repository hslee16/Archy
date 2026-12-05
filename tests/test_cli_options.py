"""Keep identical CLI path declarations in the shared decorator (#826)."""

from __future__ import annotations

import ast
import copy
from pathlib import Path
from typing import Annotated, Literal, Optional, TypeGuard

import click
import pytest
from click.testing import CliRunner
from pydantic import BaseModel, ConfigDict

_PACKAGE = Path(__file__).resolve().parents[1] / "src" / "archy"


def _canonical(node: ast.AST) -> str:
    """Dump ``node`` with every call's keywords sorted, so keyword order does not matter."""
    node = copy.deepcopy(node)
    for call in ast.walk(node):
        if isinstance(call, ast.Call):
            call.keywords.sort(key=lambda kw: kw.arg or "")
    return ast.dump(node)


def _parse_call(source: str) -> ast.Call:
    statement = ast.parse(source).body[0]
    assert isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)
    return statement.value


_INLINE_PATH_ARGUMENT = _canonical(
    _parse_call(
        'click.argument("path", type=click.Path(exists=True, file_okay=False, path_type=Path), '
        'default=".")'
    )
)


def _is_inline_path_argument(node: ast.AST) -> TypeGuard[ast.Call]:
    return isinstance(node, ast.Call) and _canonical(node) == _INLINE_PATH_ARGUMENT


def _shared_helper_nodes(path: Path, tree: ast.Module) -> set[int]:
    """Ids of every node inside ``cli_app.path_argument``, the one allowed declaration."""
    if path.name != "cli_app.py":
        return set()
    return {
        id(node)
        for function in tree.body
        if isinstance(function, ast.FunctionDef) and function.name == "path_argument"
        for node in ast.walk(function)
    }


def _inline_path_sites(path: Path) -> tuple[list[str], list[str]]:
    """Return ``(shared, duplicates)`` locations of the path declaration in ``path``."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    allowed = _shared_helper_nodes(path, tree)
    sites = [node for node in ast.walk(tree) if _is_inline_path_argument(node)]
    shared = [f"{path.name}:{node.lineno}" for node in sites if id(node) in allowed]
    duplicates = [f"{path.name}:{node.lineno}" for node in sites if id(node) not in allowed]
    return shared, duplicates


def test_path_argument_declarations_use_shared_helper() -> None:
    files = sorted(_PACKAGE.glob("cli_*.py"))
    assert len(files) > 10, "CLI module discovery must not pass vacuously"
    shared: list[str] = []
    duplicates: list[str] = []
    for path in files:
        file_shared, file_duplicates = _inline_path_sites(path)
        shared += file_shared
        duplicates += file_duplicates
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


def test_options_from_declares_one_option_per_field_and_passes_the_model(tmp_path: Path) -> None:
    from archy.cli_app import CliOption, options_from, path_argument

    class Options(BaseModel):
        model_config = ConfigDict(frozen=True)

        mode: Annotated[Literal["b", "a"], CliOption("--mode", "Pick.", show_default=True)] = "a"
        out_path: Annotated[
            Path | None,
            CliOption("--out", "File.", type=click.Path(dir_okay=False, path_type=Path)),
        ] = None
        note: Annotated[Optional[str], CliOption("--note", "Text.")] = None  # noqa: UP045
        top_n: Annotated[int, CliOption("--top", "Count.")] = 3

    received: list[tuple[Path, Options]] = []

    @click.command()
    @path_argument()
    @options_from(Options)
    def command(path: Path, options: Options) -> None:
        """Docstring kept for help."""
        received.append((path, options))

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        assert runner.invoke(command, []).exit_code == 0
        flags = ["--mode", "b", "--out", "x.html", "--note", "n", "--top", "7"]
        assert runner.invoke(command, [".", *flags]).exit_code == 0
        assert runner.invoke(command, ["--mode", "c"]).exit_code == 2
        assert runner.invoke(command, ["--top", "x"]).exit_code == 2
        assert runner.invoke(command, ["--out", "."]).exit_code == 2

    assert received == [
        (Path("."), Options(mode="a", out_path=None, note=None, top_n=3)),
        (Path("."), Options(mode="b", out_path=Path("x.html"), note="n", top_n=7)),
    ]
    assert [(p.name, p.opts) for p in command.params] == [
        ("path", ["path"]),
        ("mode", ["--mode"]),
        ("out_path", ["--out"]),
        ("note", ["--note"]),
        ("top_n", ["--top"]),
    ]
    shown = runner.invoke(command, ["--help"]).output
    assert "Docstring kept for help." in shown
    # Choice order is the Literal's, and only the field that asks shows its default.
    assert "--mode [b|a]   Pick.  [default: a]" in shown
    assert shown.count("[default:") == 1


@pytest.mark.parametrize(
    ("annotation", "default", "metadata"),
    [
        (bool, False, True),
        (float, 1.0, True),
        (int | str, 1, True),
        (int, ..., True),
        (int, 1, False),
    ],
    ids=["bool-needs-is_flag", "float", "two-member-union", "no-default", "no-CliOption"],
)
def test_options_from_refuses_a_field_it_cannot_declare(
    annotation: object, default: object, metadata: bool
) -> None:
    from pydantic import create_model

    from archy.cli_app import CliOption, options_from

    marker = CliOption("--value", "Value.") if metadata else "not a CliOption"
    model = create_model("Options", value=(Annotated[annotation, marker], default))  # ty: ignore[invalid-type-form]

    with pytest.raises(TypeError, match="option field 'value'"):
        options_from(model)(lambda options: None)


def _spy_on_render(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """Record what `render`'s body hands to the matrix builder, renderers and history reader."""
    from archy import cli_graph

    seen: dict[str, object] = {}

    def dsm_from_path(path: Path, **selectors: object) -> str:
        seen.update(selectors, path=path)
        return "matrix"

    def dsm_html(matrix: object, *, max_nodes: int) -> str:
        seen.update(matrix=matrix, max_nodes=max_nodes)
        return "<dsm>"

    def trend_html(rows: object, *, last_n: int) -> str:
        seen.update(rows=rows, last_n=last_n)
        return "<trend>"

    monkeypatch.setattr(cli_graph, "_dsm_from_path", dsm_from_path)
    monkeypatch.setattr(cli_graph, "render_dsm_html", dsm_html)
    monkeypatch.setattr(cli_graph, "render_trend_html", trend_html)
    monkeypatch.setattr(cli_graph, "read_history", lambda file: file)
    return seen


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        (
            [],
            {
                "group_by": "community",
                "weight": "imports",
                "focus": None,
                "focus_depth": 1,
                "package": None,
                "max_nodes": 300,
            },
        ),
        (
            [
                "--group",
                "layer",
                "--weight",
                "calls",
                "--focus",
                "f",
                "--focus-depth",
                "4",
                "--package",
                "p",
                "--max-nodes",
                "5",
                "--last",
                "6",
                "--view",
                "dsm",
            ],
            {
                "group_by": "layer",
                "weight": "calls",
                "focus": "f",
                "focus_depth": 4,
                "package": "p",
                "max_nodes": 5,
            },
        ),
    ],
    ids=["defaults", "every-dsm-flag"],
)
def test_render_hands_each_dsm_option_to_the_right_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flags: list[str],
    expected: dict[str, object],
) -> None:
    from archy.cli import main

    seen = _spy_on_render(monkeypatch)
    result = CliRunner().invoke(main, ["render", str(tmp_path), *flags])

    assert (result.exit_code, result.output) == (0, "<dsm>")
    assert seen == {**expected, "path": tmp_path, "matrix": "matrix"}


@pytest.mark.parametrize(("flags", "last_n"), [([], 10), (["--last", "6"], 6)])
def test_render_hands_the_trend_options_to_the_right_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flags: list[str], last_n: int
) -> None:
    from archy.cli import main

    seen = _spy_on_render(monkeypatch)
    out = tmp_path / "nested" / "trend.html"
    argv = ["render", str(tmp_path), "--view", "trend", "--out", str(out), *flags]
    result = CliRunner().invoke(main, argv)

    assert result.exit_code == 0, result.output
    assert seen == {"rows": tmp_path / ".archy" / "history.jsonl", "last_n": last_n}
    assert out.read_text(encoding="utf-8") == "<trend>"
    assert result.stderr == f"Wrote {out}\n"


def test_render_refuses_a_non_positive_last(tmp_path: Path) -> None:
    from archy.cli import main

    result = CliRunner().invoke(main, ["render", str(tmp_path), "--view", "trend", "--last", "0"])

    assert (result.exit_code, result.output) == (1, "Error: --last must be >= 1; got 0\n")


def test_render_help_shows_the_three_defaults_it_asks_for() -> None:
    from archy.cli import main

    shown = CliRunner().invoke(main, ["render", "--help"]).output
    words = " ".join(shown.split())

    assert words.count("[default:") == 3
    for default in ("dsm", "300", "10"):
        assert f"[default: {default}]" in words


def test_render_refuses_a_directory_as_out(tmp_path: Path) -> None:
    from archy.cli import main

    result = CliRunner().invoke(main, ["render", str(tmp_path), "--out", str(tmp_path)])

    assert result.exit_code == 2
    assert "Invalid value for '--out'" in result.stderr
    assert "is a directory" in result.stderr


@pytest.mark.parametrize(
    ("command", "option_order"),
    [
        (
            "dsm",
            [
                "group_by",
                "fmt",
                "weight",
                "focus",
                "focus_depth",
                "package",
                "max_nodes",
                "diff_path",
            ],
        ),
        (
            "render",
            [
                "view",
                "out_path",
                "group_by",
                "weight",
                "focus",
                "focus_depth",
                "package",
                "max_nodes",
                "last_n",
            ],
        ),
    ],
)
def test_dsm_shared_option_order(command: str, option_order: list[str]) -> None:
    from archy.cli import main

    options = [
        param.name for param in main.commands[command].params if isinstance(param, click.Option)
    ]
    assert options == option_order


@pytest.mark.parametrize(
    ("command", "help_lines"),
    [
        (
            "dsm",
            [
                "--group [community|layer|topological] How to order rows/columns. "
                "Defaults to community-detected blocks.",
                "--weight [imports|calls] Cell value: binary edge presence (imports) "
                "or call_count, floored at 1 for import-only edges (calls).",
                "--focus TEXT Qualname to focus on; keeps focus + its N-hop neighborhood.",
                "--focus-depth INTEGER Hop count for --focus (default 1).",
                "--package TEXT Keep only modules whose qualname starts with this prefix.",
                "--max-nodes INTEGER ASCII rendering refuses graphs larger than this.",
            ],
        ),
        (
            "render",
            [
                "--group [community|layer|topological] dsm view: how to order rows/columns.",
                "--weight [imports|calls] dsm view: cell value, "
                "edge presence (imports) or call_count, "
                "floored at 1 for import-only edges (calls).",
                "--focus TEXT dsm view: qualname to focus on; "
                "keeps focus + its N-hop neighborhood.",
                "--focus-depth INTEGER dsm view: hop count for --focus.",
                "--package TEXT dsm view: keep only modules whose qualname "
                "starts with this prefix.",
                "--max-nodes INTEGER dsm view: refuse to render matrices larger than this. "
                "[default: 300]",
            ],
        ),
    ],
)
def test_dsm_shared_option_help(command: str, help_lines: list[str]) -> None:
    from archy.cli import main

    result = CliRunner().invoke(main, [command, "--help"], terminal_width=200)
    assert result.exit_code == 0
    text = " ".join(result.output.split())
    positions = [text.index(line) for line in help_lines]
    assert positions == sorted(positions)


@pytest.mark.parametrize(
    "command,max_nodes,show_default", [("dsm", 80, None), ("render", 300, True)]
)
def test_dsm_shared_option_defaults(
    command: str, max_nodes: int, show_default: bool | None
) -> None:
    from archy.cli import main

    options = {
        param.name: param
        for param in main.commands[command].params
        if isinstance(param, click.Option)
    }
    assert [
        options[name].default
        for name in ("group_by", "weight", "focus", "focus_depth", "package", "max_nodes")
    ] == ["community", "imports", None, 1, None, max_nodes]
    assert options["max_nodes"].show_default == show_default
