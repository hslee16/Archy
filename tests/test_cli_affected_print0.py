"""NUL-delimited quiet output from the affected command."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import cli_graph
from archy.cli import main
from tests.cli_helpers import _DELETED_NOTE, _make_app_with_test_module, _repo_with_deleted_module


def test_print0_preserves_path_bytes(tmp_path: Path):
    project = tmp_path / "café with spaces"
    project.mkdir()
    _make_app_with_test_module(project)
    first = project / "tests" / "test_core.py"
    second = project / "tests" / "test_other.py"
    second.write_text(first.read_text())

    args = ["affected", str(project), "app/core.py", "--quiet", "--print0"]
    result = CliRunner().invoke(main, args)

    assert result.exit_code == 0, result.output
    assert result.stdout_bytes.split(b"\0") == [
        os.fsencode(first.resolve()),
        os.fsencode(second.resolve()),
        b"",
    ]
    assert result.stderr == ""


@pytest.mark.skipif(os.name != "posix", reason="POSIX paths use surrogateescape")
def test_print0_preserves_surrogate_escaped_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _make_app_with_test_module(tmp_path)
    monkeypatch.setattr(cli_graph, "_affected_test_paths", lambda *_: ["test_\udcff.py"])

    args = ["affected", str(tmp_path), "app/core.py", "--quiet", "--print0"]
    result = CliRunner().invoke(main, args)

    assert result.exit_code == 0, result.output
    assert result.stdout_bytes == b"test_\xff.py\0"


def test_print0_keeps_deleted_path_diagnostics_off_stdout(tmp_path: Path):
    repo = _repo_with_deleted_module(tmp_path)
    args = ["affected", str(repo), "--stdin", "-q", "--print0"]
    result = CliRunner().invoke(main, args, input="pkg/a.py\n")

    assert result.exit_code == 0, result.output
    assert result.stdout_bytes == b""
    assert _DELETED_NOTE in result.stderr
    assert "pkg/a.py" in result.stderr


@pytest.mark.parametrize("extra_flags", [[], ["--json"]])
def test_print0_requires_quiet(tmp_path: Path, extra_flags: list[str]):
    args = ["affected", str(tmp_path), "app/core.py", "--print0", *extra_flags]
    result = CliRunner().invoke(main, args)

    assert result.exit_code == 2, result.output
    assert "--print0 requires --quiet" in result.stderr
