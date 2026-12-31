"""A file CPython's parser gives up on is an unparsed file, not a traceback (#1871).

`ast.parse` fails on a very long expression with a `RecursionError` or a
`MemoryError`, neither a `SyntaxError`. Which sources do that depends on the
interpreter, so the command tests do not rely on one: `pkg/m.py` carries a marker
and `ast.parse`, as `archy.source_files` sees it, is made to fail on it with the
exception under test. Two further tests take the real sources from the ticket and
skip, saying so, on an interpreter that parses them.
"""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from archy import source_files
from archy.cli import main
from archy.simulate_uses import UNREAD
from archy.source_files import TOO_DEEP, parse_expression, parse_python

MARKER = "TOO_DEEP_FOR_THE_PARSER"
GIVES_UP = (
    RecursionError("maximum recursion depth exceeded"),
    MemoryError("Parser stack overflowed"),
)
IDS = ["RecursionError", "MemoryError"]

REAL = {
    "a long flat sum": "TOTAL = " + "1 + " * 10000 + "1\n",
    "deeply nested lambdas": "F = " + "lambda: " * 3000 + "1\n",
}


class _GivingUp:
    """`ast`, with a `parse` that fails on the marked source."""

    def __init__(self, failure: BaseException) -> None:
        self._failure = failure
        self.failed = 0

    def __getattr__(self, name: str):
        return getattr(ast, name)

    def parse(self, source: str | bytes, *args, **kwargs):
        text = source.decode("utf-8", "replace") if isinstance(source, bytes) else source
        if MARKER in text:
            self.failed += 1
            raise self._failure
        return ast.parse(source, *args, **kwargs)


@pytest.fixture(params=GIVES_UP, ids=IDS)
def parser(request, monkeypatch) -> _GivingUp:
    giving_up = _GivingUp(request.param)
    monkeypatch.setattr(source_files, "ast", giving_up)
    return giving_up


@pytest.fixture
def project(tmp_path: Path, monkeypatch) -> Path:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "m.py").write_text(f"def f():\n    return '{MARKER}'\n")
    (tmp_path / "pkg" / "fine.py").write_text("def ok():\n    return 1\n")
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "start"], check=True)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _run(*argv: str) -> Result:
    result = CliRunner().invoke(main, list(argv))
    assert result.exception is None or isinstance(result.exception, SystemExit), result.exception
    assert "Traceback" not in result.output
    return result


@pytest.mark.parametrize("failure", GIVES_UP, ids=IDS)
def test_the_helper_raises_a_syntax_error(monkeypatch, failure: BaseException):
    monkeypatch.setattr(source_files, "ast", _GivingUp(failure))

    with pytest.raises(SyntaxError, match=TOO_DEEP) as module:
        parse_python(f"x = '{MARKER}'\n")
    with pytest.raises(SyntaxError, match=TOO_DEEP) as expression:
        parse_expression(f"'{MARKER}'")

    assert module.value.__cause__ is failure
    assert expression.value.__cause__ is failure


def test_the_helper_parses_what_parses():
    assert isinstance(parse_python("x = 1\n"), ast.Module)
    assert isinstance(parse_python(b"# -*- coding: latin-1 -*-\nx = '\xe9'\n"), ast.Module)
    assert isinstance(parse_expression("a.b"), ast.Attribute)
    with pytest.raises(SyntaxError, match="invalid syntax"):
        parse_python("def (:\n")


@pytest.mark.parametrize("source", REAL.values(), ids=REAL.keys())
def test_the_sources_from_the_ticket_are_syntax_errors(source: str):
    try:
        ast.parse(source)
    except (RecursionError, MemoryError):
        pass
    else:
        pytest.skip("this interpreter parses the source, so there is nothing to convert")

    with pytest.raises(SyntaxError, match=TOO_DEEP):
        parse_python(source)


_PARSERS = {"parse", "literal_eval"}


def _names_of_ast(tree: ast.AST) -> set[str]:
    """What `ast` is called in the module: itself, and any `import ast as x`."""
    imports = [node for node in ast.walk(tree) if isinstance(node, ast.Import)]
    renamed = {a.asname for node in imports for a in node.names if a.name == "ast" and a.asname}
    return {"ast"} | renamed


def _imported_parsers(node: ast.AST) -> list[str]:
    if not isinstance(node, ast.ImportFrom) or node.module != "ast":
        return []
    return [f"from ast import {a.name}" for a in node.names if a.name in _PARSERS]


def _parser_reference(node: ast.AST, modules: set[str]) -> list[str]:
    """`ast.parse` under any name of `ast`, or a builtin that reaches the parser."""
    if isinstance(node, ast.Name):
        return [node.id] if node.id in {"compile", "__import__"} else []
    if not isinstance(node, ast.Attribute) or node.attr not in _PARSERS:
        return []
    named = isinstance(node.value, ast.Name) and node.value.id in modules
    return [f"ast.{node.attr}"] if named else []


def _parses_python(source: str) -> list[str]:
    """Each way `source` reaches CPython's parser, however `ast` is spelled."""
    tree = ast.parse(source)
    modules = _names_of_ast(tree)
    nodes = list(ast.walk(tree))
    imported = [found for node in nodes for found in _imported_parsers(node)]
    return imported + [found for node in nodes for found in _parser_reference(node, modules)]


@pytest.mark.parametrize(
    "source, expected",
    [
        ("import ast\nast.parse('1')\n", ["ast.parse"]),
        ("import ast as tree\ntree.parse('1')\n", ["ast.parse"]),
        ("import ast\nread = ast.parse\n", ["ast.parse"]),
        ("from ast import parse\n", ["from ast import parse"]),
        ("import ast\nast.literal_eval('1')\n", ["ast.literal_eval"]),
        ("compile('1', 'f', 'exec', 1024)\n", ["compile"]),
        ("__import__('ast').parse('1')\n", ["__import__"]),
        # Reading a tree someone else parsed is not parsing.
        ("import ast\nast.walk(tree)\nparser.parse('1')\nre.compile('x')\n", []),
    ],
)
def test_the_detector_sees_each_way_of_parsing(source: str, expected: list[str]):
    assert _parses_python(source) == expected


def test_no_reader_parses_python_itself():
    """The helper is the one caller, so a reader cannot be left out of it again. Some
    readers have no command test below: this is what covers them."""
    package = Path(source_files.__file__).parent
    by_file = {
        path.relative_to(package).as_posix(): _parses_python(path.read_text(encoding="utf-8"))
        for path in sorted(package.rglob("*.py"))
    }

    assert by_file["source_files.py"] == ["ast.parse", "ast.parse"]
    assert {name: found for name, found in by_file.items() if found} == {
        "source_files.py": ["ast.parse", "ast.parse"]
    }


def test_health_skips_the_file_and_reads_the_rest(project: Path, parser: _GivingUp):
    result = _run("health", ".", "--format", "json")

    payload = json.loads(result.stdout)
    assert result.exit_code == 0
    assert parser.failed
    assert [(s["path"], s["reason"]) for s in payload["skipped"]] == [
        ("pkg/m.py", f"SyntaxError: {TOO_DEEP}")
    ]
    assert payload["files_scanned"] >= 2


@pytest.mark.parametrize("command", ["conventions", "brief"])
def test_the_census_lists_the_module_as_unparsed(project: Path, parser: _GivingUp, command: str):
    result = _run(command, ".", "--format", "json")

    payload = json.loads(result.stdout)
    census = payload.get("conventions", payload)
    assert result.exit_code == 0
    assert parser.failed
    assert [(m["path"], m["reason"]) for m in census["unparsed_modules"]] == [
        ("pkg/m.py", f"SyntaxError: {TOO_DEEP}")
    ]


def test_a_module_view_says_the_module_could_not_be_parsed(project: Path, parser: _GivingUp):
    result = _run("conventions", ".", "--module", "pkg.m")

    assert result.exit_code == 0
    assert parser.failed
    assert "could not be parsed" in result.output
    assert TOO_DEEP in result.output


def test_emit_headers_checks_the_modules_it_can_read(project: Path, parser: _GivingUp):
    """Exit 1 is the stale header of `pkg.fine`, the usual verdict, and not a crash."""
    result = _run("conventions", ".", "--emit-headers", "--check")

    assert result.exit_code == 1
    assert parser.failed
    assert "pkg.fine" in result.output


def test_function_hotspots_refuse_the_file_in_one_line(project: Path, parser: _GivingUp):
    result = _run("hotspots", ".", "--functions", "pkg/m.py")

    assert result.exit_code == 2
    assert parser.failed
    assert "pkg/m.py does not parse" in result.stderr
    assert TOO_DEEP in result.stderr


def test_a_baseline_is_written_with_the_file_skipped(project: Path, parser: _GivingUp):
    out = project.parent / f"{project.name}-baseline.json"

    result = _run("snapshot", ".", "--out", str(out))

    assert result.exit_code == 0
    assert parser.failed
    assert json.loads(out.read_text())["smells"]["skipped"] == [
        {"path": "pkg/m.py", "reason": f"SyntaxError: {TOO_DEEP}"}
    ]


def test_a_comparison_with_a_ref_finishes(project: Path, parser: _GivingUp):
    result = _run("score", ".", "--compare-to", "HEAD")

    assert result.exit_code == 0
    assert parser.failed
    assert "NOT COMPARED" not in result.output


def test_a_simulated_move_reports_the_file_it_could_not_read(project: Path, parser: _GivingUp):
    (project / "pkg" / "user.py").write_text(
        f"import pkg.fine\n\nX = pkg.fine.ok()\nM = '{MARKER}'\n"
    )

    result = _run("simulate", ".", "--move", "pkg.fine:pkg.zzz", "--format", "json")

    assert result.exit_code == 0
    assert parser.failed
    assert UNREAD in result.stdout
