"""A release above a declared ceiling is reported, since nothing else would say (#765, #1889)."""

from __future__ import annotations

import importlib.util
import sys
import urllib.error
from pathlib import Path

import pytest

pytest.importorskip("tomllib", reason="the script runs on the runner's Python, 3.11 or later")

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("ceilings", ROOT / "scripts" / "ceilings.py")
assert _spec is not None and _spec.loader is not None
script = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = script
_spec.loader.exec_module(script)

PROJECT = {
    "project": {
        "dependencies": ["click>=8.1", "mcp>=1.28.1,<3", "Pinned<=4"],
        "optional-dependencies": {
            "contracts": [
                "import-linter>=2.11,<2.16 ; python_version < '3.11'",
                "import-linter>=2.11,<2.19 ; python_version >= '3.11'",
            ]
        },
    },
    # import-linter a third time, lower and last: the highest wins, not the latest.
    "dependency-groups": {
        "dev": ["Grimp >=3.18, <4.0, <5", {"include-group": "x"}, "import-linter<2.10"]
    },
}


def test_the_ceilings_are_the_exclusive_upper_bounds_and_the_highest_per_package():
    # click has no upper bound and `<=4` is inclusive, so neither is a ceiling.
    # import-linter: 2.19, the higher of its two declarations, and not 3.11,
    # which is the marker's number. grimp: 4.0, the tighter bound of one line.
    assert script.ceilings(PROJECT) == {"mcp": (3,), "import-linter": (2, 19), "grimp": (4, 0)}


@pytest.mark.parametrize(
    ("latest", "ceiling", "expected"),
    [
        ((2, 18), (2, 19), False),
        ((2, 18, 9), (2, 19), False),
        ((2, 19), (2, 19), True),  # `<2.19` leaves 2.19 itself out
        ((2, 19, 0), (2, 19), True),
        ((3,), (3, 0), True),  # a shorter number is padded: 3 is 3.0
        ((3,), (2, 19), True),
        ((2, 4, 1), (3,), False),
        ((3, 0, 0), (3,), True),
        ((2, 2), (2, 19), False),  # compared as numbers: 2.2 is below 2.19
    ],
)
def test_a_release_at_or_above_the_ceiling_is_outside(latest, ceiling, expected):
    assert script.outside(latest, ceiling) is expected


def test_only_the_packages_whose_newest_release_is_left_out_are_reported():
    newest = {"mcp": "2.4.1", "import-linter": "2.19", "grimp": "4.0.1"}
    lines = script.report(PROJECT, newest.__getitem__)

    assert [line.split(" is released")[0] for line in lines] == [
        "grimp 4.0.1",
        "import-linter 2.19",
    ]
    assert "<4.0" in lines[0] and "<2.19" in lines[1]


def test_the_run_fails_when_a_release_is_left_out_and_names_it(capsys):
    assert script.main(lambda name: "99.0") == 1
    printed = capsys.readouterr().out
    assert "mcp 99.0" in printed and "import-linter 99.0" in printed


def test_the_run_passes_when_every_ceiling_holds_the_newest_release(capsys):
    assert script.main(lambda name: "0.1") == 0
    assert "import-linter" in capsys.readouterr().out  # says what it looked at


def test_archy_s_own_ceilings_are_found():
    """Were the parse to find none, the weekly job would pass having checked nothing."""
    own = script.ceilings(script.tomllib.loads(script.PYPROJECT.read_text(encoding="utf-8")))
    assert {"mcp", "import-linter"} <= set(own)
    assert all(len(ceiling) >= 1 for ceiling in own.values())


@pytest.mark.parametrize(
    "failure", [urllib.error.URLError("down"), TimeoutError(), KeyError("info"), ValueError("x")]
)
def test_pypi_not_answering_is_its_own_exit_code_not_a_pass(failure, capsys):
    def newest(name: str) -> str:
        raise failure

    assert script.main(newest) == 2
    assert "PyPI" in capsys.readouterr().err
