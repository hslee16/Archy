"""A base is the class its name meant where the `class` statement is (#1027).

Each expectation is read off the fixture by hand, from how Python binds names
in order.
"""

from __future__ import annotations

import ast
from pathlib import Path

from tests.test_conventions_classes import _families, _index, _report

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


def test_a_class_nested_in_a_class_derives_from_the_import_it_is_named_after(tmp_path: Path):
    """`class O: class Error(Error)` with `Error` imported at the top: the base is the import.

    Read off the index, not a family report: the nested class and its base share a
    name, which a family lists once.
    """
    _report(
        tmp_path,
        {
            "a.py": "class Error(Exception): pass\n",
            "c.py": "from .a import Error\nclass O:\n    class Error(Error): pass\n",
        },
    )
    index = _index(tmp_path)
    nested = index.nodes["pkg.c", "Error"]

    assert index.base_of("pkg.c", nested, nested.bases[0]) == ("pkg.a", "Error")


def test_a_nested_class_is_never_its_own_base(tmp_path: Path):
    """The top-level `Error` and the nested one share a key, so a link would be a loop."""
    _report(
        tmp_path,
        {"c.py": "class Error(Exception): pass\nclass O:\n    class Error(Error): pass\n"},
    )
    index = _index(tmp_path)
    tree = ast.parse((tmp_path / "pkg" / "c.py").read_text(encoding="utf-8"))
    nested = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.col_offset > 0)

    assert index.base_of("pkg.c", nested, nested.bases[0]) is None
