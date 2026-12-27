"""`score --strict` says which baseline it reads (#916): the two files drift apart."""

from __future__ import annotations

import re

from click.testing import CliRunner

from archy.cli import main


def test_strict_help_names_the_history_file_and_not_the_snapshot() -> None:
    out = CliRunner().invoke(main, ["score", "--help"]).output
    text = re.sub(r"\s+", " ", out)

    assert "from .archy/history.jsonl (written by --record)" in text
    assert "not from .archy/baseline.json (written by archy snapshot, read by archy diff)" in text
