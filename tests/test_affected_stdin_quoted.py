from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.cli_graph import _unquote_git_path


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("app/plain.py\n", "app/plain.py"),
        ('"app/unclosed.py\n', '"app/unclosed.py'),
        ('app/unopened.py"\n', 'app/unopened.py"'),
        ('"\n', '"'),
        ('"app/a\\\\b.py"\n', "app/a\\b.py"),
        ('"app/a\\"b.py"\n', 'app/a"b.py'),
        ('"app/a\\tb.py"\n', "app/a\tb.py"),
        ('"app/crlf.py"\r\n', "app/crlf.py"),
        ('"app/caf\\303\\251.py"\n', "app/café.py"),
        ('"app/caf\\351.py"\n', '"app/caf\\351.py"'),
    ],
)
def test_unquote_git_path_cases(raw: str, expected: str):
    assert _unquote_git_path(raw) == expected


def test_affected_stdin_non_utf8_quoted_path_does_not_crash_text_output(tmp_path: Path):
    pkg = tmp_path / "app"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "mod.py").write_text("value = 1\n", encoding="utf-8")

    result = CliRunner().invoke(
        main, ["affected", str(tmp_path), "--stdin"], input='"app/caf\\351.py"\n'
    )
    assert result.exit_code == 0, result.output
    assert "caf\\351.py" in result.output


def test_affected_stdin_decodes_git_quoted_paths(tmp_path: Path):
    pkg = tmp_path / "app"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "café.py").write_text("value = 1\n", encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "__init__.py").write_text("", encoding="utf-8")
    (tests / "test_cafe.py").write_text(
        "from app import café\n\ndef test_val():\n    assert café.value == 1\n",
        encoding="utf-8",
    )

    quoted = '"app/caf\\303\\251.py"\n'
    result = CliRunner().invoke(
        main, ["affected", str(tmp_path), "--stdin", "--json"], input=quoted
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["changed"] == ["app.café"]
    assert payload["impacted_tests"] == ["tests.test_cafe"]
    assert payload["unresolved"] == []
