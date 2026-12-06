"""Tests for `archy render --out` error handling."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main


def test_render_empty_out_is_one_line_error(tmp_path: Path):
    (tmp_path / "m.py").write_text("x = 1\n", encoding="utf-8")
    result = CliRunner().invoke(main, ["render", str(tmp_path), "--out", ""])
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert result.stderr.startswith("Error: ")
    assert result.stderr.count("\n") == 1
    assert "." in result.stderr


def test_render_out_under_file_parent_is_one_line_error(tmp_path: Path):
    (tmp_path / "m.py").write_text("x = 1\n", encoding="utf-8")
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("file", encoding="utf-8")
    target = blocker / "out.html"
    result = CliRunner().invoke(main, ["render", str(tmp_path), "--out", str(target)])
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert result.stderr.startswith("Error: ")
    assert result.stderr.count("\n") == 1
    assert str(target) in result.stderr


def test_render_undecodable_out_is_one_line_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "m.py").write_text("x = 1\n", encoding="utf-8")
    target = tmp_path / "bad\udcff.html"

    def fail_encode(self: Path, *args: object, **kwargs: object) -> int:
        raise UnicodeEncodeError("utf-8", str(self), 0, 1, "surrogates not allowed")

    monkeypatch.setattr(Path, "write_text", fail_encode)
    result = CliRunner().invoke(main, ["render", str(tmp_path), "--out", str(target)])
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert result.stderr.startswith("Error: ")
    assert result.stderr.count("\n") == 1
    assert "bad\\udcff.html" in result.stderr
