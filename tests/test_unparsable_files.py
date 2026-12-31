"""A file the parser rejects with something other than its decode error (#1751).

An integer past the str-digit limit is a bare `ValueError`, nesting too deep is
a `RecursionError`, and PyYAML's constructors leak `KeyError` and others for a
value they cannot build. Each reader treats these as it treats bad syntax.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from archy.cli import main

_DEEP = "[" * 100_000 + "]" * 100_000
_BIG = "1" * 5_000
_BOTH = pytest.mark.parametrize("value", [_DEEP, _BIG], ids=["deep", "bigint"])


def _project(root: Path, files: dict[str, str]) -> Path:
    for name, text in {"pkg/__init__.py": "", "pkg/a.py": "", **files}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def _run(*args: str, home: Path | None = None) -> Result:
    env = {"HOME": str(home)} if home else None
    result = CliRunner().invoke(main, list(args), env=env)
    assert result.exception is None or isinstance(result.exception, SystemExit), result.exception
    return result


def _why(value: str, said: str) -> tuple[str, ...]:
    """The reason to expect, where every Python gives the same one.

    Python 3.15 parses the deeply nested list that older ones give up on, so
    there the refusal is for its shape and not for its syntax.
    """
    return () if value == _DEEP and sys.version_info >= (3, 15) else (said,)


def _assert_refused(result: Result, exit_code: int, *said: str) -> None:
    assert result.exit_code == exit_code, result.output
    for words in said:
        assert words in result.output


@_BOTH
def test_a_baseline_is_refused(tmp_path: Path, value: str):
    root = _project(tmp_path, {".archy/baseline.json": value})

    _assert_refused(_run("diff", str(root)), 2, "baseline.json", *_why(value, "invalid JSON"))


@_BOTH
def test_a_dsm_file_is_refused(tmp_path: Path, value: str):
    root = _project(tmp_path, {"old.json": value})

    result = _run("dsm", str(root), "--diff", str(root / "old.json"))

    _assert_refused(result, 2, "old.json")


@_BOTH
@pytest.mark.parametrize(
    "client",
    [
        ("claude", ".mcp.json", "", "JSON decode error"),
        ("codex", ".codex/config.toml", "a=", "TOML decode error"),
    ],
    ids=["claude", "codex"],
)
def test_install_refuses_a_client_config(
    tmp_path: Path, value: str, client: tuple[str, str, str, str]
):
    target, name, prefix, said = client
    root = _project(tmp_path / "project", {name: prefix + value})

    result = _run(
        "install", "--target", target, "--location", "local",
        "--project-root", str(root), "-y", home=tmp_path / "home",
    )  # fmt: skip

    _assert_refused(result, 1, name, *_why(value, said))


@pytest.mark.parametrize("text", [_DEEP, "[1]"], ids=["deep", "not-an-object"])
def test_install_passes_over_a_plugin_manifest(tmp_path: Path, text: str):
    home = _project(tmp_path / "home", {".claude/plugins/x/.claude-plugin/plugin.json": text})
    root = _project(tmp_path / "project", {})

    result = _run(
        "install", "--target", "claude", "--location", "local",
        "--project-root", str(root), "-y", home=home,
    )  # fmt: skip

    assert result.exit_code == 0, result.output
    assert (root / ".mcp.json").exists()


@pytest.mark.parametrize(
    "value",
    [_DEEP, _BIG, "2020-13-45", "!!bool abc", "!!int ''", "!!timestamp abc"],
    ids=["deep", "bigint", "date", "bool", "int", "timestamp"],
)
def test_archy_yaml_is_refused(tmp_path: Path, value: str):
    root = _project(tmp_path, {"archy.yaml": f"a: {value}\n"})

    _assert_refused(_run("check", str(root)), 2, "could not parse YAML", "archy.yaml")


@_BOTH
def test_a_pyproject_is_scanned_past(tmp_path: Path, value: str):
    root = _project(tmp_path, {"pyproject.toml": f"a={value}\n"})

    assert _run("cycles", str(root)).exit_code == 0
    assert _run("affected", str(root), str(root / "pkg/a.py")).exit_code == 0
    _assert_refused(_run("contracts", str(root)), 2, "import-linter")


@_BOTH
def test_a_workspace_member_pyproject_is_scanned_past(tmp_path: Path, value: str):
    root = _project(
        tmp_path,
        {
            "pyproject.toml": '[tool.uv.workspace]\nmembers = ["m"]\n',
            "m/pyproject.toml": f"a={value}\n",
            "m/mm.py": "",
        },
    )

    assert _run("affected", str(root), str(root / "pkg/a.py")).exit_code == 0
