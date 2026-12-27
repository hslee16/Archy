"""Text output must survive a stdout that cannot encode every character (#1877).

Windows gives a piped stdout the ANSI code page, so the trend sparkline and the
`conventions --module` glyphs ended in a UnicodeEncodeError and exit 1, which
reads as a finding. PYTHONIOENCODING gives a pipe that encoding on every OS; its
handler defaults to `strict`, while a real Windows pipe has `surrogateescape`.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


def _archy(*args: str, encoding: str) -> subprocess.CompletedProcess[bytes]:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONUTF8"}
    return subprocess.run(
        [str(Path(sys.executable).parent / "archy"), *args],
        capture_output=True,
        check=False,
        env={**env, "PYTHONIOENCODING": encoding},
    )


@pytest.fixture
def project(tmp_path: Path) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "core.py").write_text("x = 1\n")
    (pkg / "api.py").write_text("from pkg import core\n")
    recorded = _archy("score", str(tmp_path), "--record", encoding="utf-8")
    assert recorded.returncode == 0, recorded.stderr
    return tmp_path


@pytest.mark.parametrize("encoding", ["cp1252", "cp1252:surrogateescape"])
@pytest.mark.parametrize(
    ("command", "glyph"),
    [
        (("trend",), "\u2585"),
        (("conventions", "--module", "pkg.api"), "\U0001f534"),
    ],
)
def test_glyphs_are_escaped_only_when_stdout_cannot_encode_them(
    project: Path, command: tuple[str, ...], glyph: str, encoding: str
):
    name, *options = command

    cp1252 = _archy(name, str(project), *options, encoding=encoding)
    assert cp1252.returncode == 0, cp1252.stderr
    assert glyph.encode("ascii", "backslashreplace") in cp1252.stdout

    utf8 = _archy(name, str(project), *options, encoding="utf-8")
    assert utf8.returncode == 0, utf8.stderr
    assert glyph.encode("utf-8") in utf8.stdout


def test_a_surrogate_escaped_byte_is_still_written_as_itself():
    code = (
        "import sys; from archy.cli_app import _escape_unencodable_stdout as escape;"
        "escape(); sys.stdout.write('a\\udcff\\u2585b')"
    )
    env = {**os.environ, "PYTHONIOENCODING": "cp1252:surrogateescape"}
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, check=False, env=env)
    assert proc.stdout == b"a\xff\\u2585b", proc.stderr


def test_an_explicit_error_handler_is_kept(project: Path):
    proc = _archy("trend", str(project), encoding="cp1252:replace")
    assert proc.returncode == 0, proc.stderr
    assert b"?" in proc.stdout
    assert b"\\u2585" not in proc.stdout
