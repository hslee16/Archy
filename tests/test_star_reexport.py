"""`from .a import *` and `import pkg.mod as name` in an `__init__` are followed (#1936)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.graph import build_graph

_A = '__all__ = ["helper"]\ndef helper(): pass\ndef hidden(): pass\n'


def _successors(root: Path, init: str, name: str = "helper") -> list[str]:
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text(init)
    (root / "pkg" / "a.py").write_text(_A)
    (root / "pkg" / "b.py").write_text("def helper(): pass\n")
    (root / "pkg" / "nested.py").write_text("from .b import *\n")
    (root / "pkg" / "computed.py").write_text("NAMES = ['helper']\n__all__ = NAMES\n")
    (root / "pkg" / "handled.py").write_text(
        "try:\n    import nope\nexcept ImportError:\n    helper = 1\n"
    )
    (root / "pkg" / "aliased.py").write_text("import json as helper\ndef other(): pass\n")
    (root / "consumer.py").write_text(f"from pkg import {name}\n")
    return list(build_graph(root).successors("consumer"))


@pytest.mark.parametrize(
    "init,expected",
    [
        ("from .a import *\n", "pkg.a"),
        ("from pkg.a import *\n", "pkg.a"),
        ("from .a import *\nfrom .b import helper\n", "pkg.b"),
        ("from .b import helper\nfrom .a import *\n", "pkg.b"),
        ("from .a import *\nfrom .b import *\n", "pkg"),
        ("from .a import *\nfrom .nested import *\n", "pkg"),
        ("from .a import *\nfrom fractions import Fraction as helper\n", "pkg"),
        ("from .a import *\nimport json as helper\n", "pkg"),
        ("from .a import *\nfrom os.path import *\n", "pkg"),
        ("from .a import *\nif 1:\n    helper = 5\n", "pkg"),
        ("import pkg.a as helper\nimport json as helper\n", "pkg"),
        ("from .a import *\nfor helper in [1]:\n    pass\n", "pkg"),
        ("from .a import *\nglobals()['helper'] = 5\n", "pkg"),
        ("from .a import *\nif (helper := 5):\n    pass\n", "pkg"),
        ("from .a import *\nx = (helper := 5)\n", "pkg"),
        ("from .a import *\nfrom .computed import *\n", "pkg"),
        ("from .a import *\nfrom .handled import *\n", "pkg"),
        ("from .a import *\nfrom .aliased import *\n", "pkg"),
        ("from . import a\nfrom .a import *\n__all__ = a.__all__\n", "pkg.a"),
        ("from .a import *\ndef helper(): pass\n", "pkg"),
        ("import pkg.a as helper\n", "pkg.a"),
    ],
    ids=[
        "star",
        "absolute-star",
        "named-later",
        "a-named-import-is-not-overridden",
        "two-stars",
        "a-star-that-cannot-be-seen-through",
        "a-later-external-name",
        "a-later-external-module",
        "an-external-star",
        "a-conditional-rebind",
        "an-alias-then-an-external-one",
        "a-loop-rebind",
        "a-globals-write",
        "a-walrus-in-a-test",
        "a-walrus-in-a-value",
        "a-computed-all",
        "an-except-handler",
        "a-star-that-gives-an-import",
        "an-all-built-from-the-target",
        "defined-later",
        "alias",
    ],
)
def test_the_consumer_reaches_the_definer(tmp_path: Path, init: str, expected: str):
    assert _successors(tmp_path, init) == [expected]


def test_a_name_left_out_of_all_stays_on_the_package(tmp_path: Path):
    assert _successors(tmp_path, "from .a import *\n", "hidden") == ["pkg"]
