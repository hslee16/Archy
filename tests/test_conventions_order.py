"""A base is the class its name meant where the `class` statement is (#1027).

Each expectation is read off the fixture by hand, from how Python binds names
in order.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_conventions_classes import _families, _report

BASES = {
    "a.py": "class Error(Exception): pass\n",
    "b.py": "class Error(Exception): pass\n",
}


def test_a_star_import_after_an_explicit_one_rebinds_the_name(tmp_path: Path):
    """`from .a import Error` then `from .b import *`: `Error` is b's at the class."""
    report = _report(
        tmp_path,
        {**BASES, "c.py": "from .a import Error\nfrom .b import *\nclass Child(Error): pass\n"},
    )
    assert _families(report) == {("Error", "pkg.b", ("Child", "Error"))}
    assert sorted(b["count"] for b in report["bases"]) == [2]


def test_a_star_import_after_a_local_class_rebinds_the_name(tmp_path: Path):
    report = _report(
        tmp_path,
        {
            "b.py": "class Error(Exception): pass\n",
            "c.py": "class Error(Exception): pass\nfrom .b import *\nclass Child(Error): pass\n",
        },
    )
    assert _families(report) == {("Error", "pkg.b", ("Child", "Error"))}


def test_a_name_rebound_after_its_class_statement_does_not_move_the_base(tmp_path: Path):
    """`Child` is written while `Error` is a's; the later import is b's."""
    report = _report(
        tmp_path,
        {
            **BASES,
            "c.py": "from .a import Error\nclass Child(Error): pass\nfrom .b import Error\n",
        },
    )
    assert _families(report) == {("Error", "pkg.a", ("Child", "Error"))}


def test_a_star_import_before_the_explicit_one_loses_to_it(tmp_path: Path):
    """The order check must not turn every star into a winner."""
    report = _report(
        tmp_path,
        {**BASES, "c.py": "from .b import *\nfrom .a import Error\nclass Child(Error): pass\n"},
    )
    assert _families(report) == {("Error", "pkg.a", ("Child", "Error"))}
