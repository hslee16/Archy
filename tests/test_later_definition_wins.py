"""A definition written after an import in `__init__.py` takes the name (#1935)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.graph import build_graph


def _successors(root: Path, init: str) -> list[str]:
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text(init)
    (root / "pkg" / "impl.py").write_text("def thing(): pass\n")
    (root / "consumer.py").write_text("from pkg import thing\n")
    return list(build_graph(root).successors("consumer"))


_IMPORT = "from .impl import thing\n"


@pytest.mark.parametrize(
    "init,expected",
    [
        (_IMPORT + "def thing(): pass\n", "pkg"),
        (_IMPORT + "class thing: pass\n", "pkg"),
        (_IMPORT + "thing = 1\n", "pkg"),
        ("def thing(): pass\n" + _IMPORT, "pkg.impl"),
        (_IMPORT + "thing: int\n", "pkg.impl"),
        (_IMPORT + "if 0:\n    thing = None\n", "pkg.impl"),
        (_IMPORT + "try:\n    pass\nexcept ImportError:\n    thing = None\n", "pkg.impl"),
        (
            "TYPE_CHECKING = False\nthing = 1\nif TYPE_CHECKING:\n    " + _IMPORT,
            "pkg",
        ),
        (_IMPORT + "thing = thing\n", "pkg.impl"),
        (_IMPORT + "thing = other.thing\n", "pkg"),
        (_IMPORT + "thing = dict(thing=1)\n", "pkg"),
        (_IMPORT + "thing = thing or None\n", "pkg.impl"),
        (_IMPORT + "thing, other = thing, 1\n", "pkg.impl"),
        (_IMPORT + "for _ in ():\n    thing = None\n", "pkg.impl"),
        ("def __getattr__(name):\n    " + _IMPORT + "    return thing\nthing = None\n", "pkg.impl"),
    ],
    ids=[
        "def",
        "class",
        "assignment",
        "import-is-later",
        "annotation-only",
        "in-a-branch",
        "in-a-handler",
        "type-checking-import",
        "itself",
        "another-objects-attribute",
        "a-keyword-of-that-name",
        "itself-or-a-default",
        "itself-in-a-tuple",
        "in-a-loop",
        "a-lazy-getattr",
    ],
)
def test_the_last_binding_that_runs_has_the_name(tmp_path: Path, init: str, expected: str):
    assert _successors(tmp_path, init) == [expected]
