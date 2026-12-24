"""A `health.paths` section an earlier glob shadows is refused (#1588)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main

_OFF = "{smells: {Large Method: {enabled: false}}}"


def _health(tmp_path: Path, *globs: str) -> tuple[int, str]:
    for name in ("app/domain/model.py", "app/main.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("def f():\n    return 1\n")
    sections = "".join(f"    '{glob}': {_OFF}\n" for glob in globs)
    (tmp_path / "archy.yaml").write_text(f"health:\n  paths:\n{sections}")
    result = CliRunner().invoke(main, ["health", str(tmp_path)])
    return result.exit_code, result.output


def test_a_section_an_earlier_one_covers_is_refused_and_named(tmp_path: Path):
    code, output = _health(tmp_path, "app/**", "app/domain/**")

    assert code != 0
    assert "'app/domain/**'" in output
    assert "only files an earlier section claims" in output


def test_a_section_that_matches_nothing_still_says_so(tmp_path: Path):
    code, output = _health(tmp_path, "app/**", "lib/**")

    assert code != 0
    assert "matches no Python file" in output


@pytest.mark.parametrize("globs", [("app/domain/**", "app/**"), ("app/**", "**")])
def test_a_section_left_with_a_file_of_its_own_is_accepted(tmp_path: Path, globs: tuple):
    (tmp_path / "top.py").write_text("")

    code, output = _health(tmp_path, *globs)

    assert code == 0, output
