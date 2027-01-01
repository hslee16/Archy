"""An import inside a function of an `__init__` is not a re-export (#1934)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.graph import build_graph


def _successors(root: Path, init: str) -> list[str]:
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text(init)
    (root / "pkg" / "impl.py").write_text("def thing(): pass\n")
    (root / "pkg" / "other.py").write_text("def thing(): pass\n")
    (root / "consumer.py").write_text("from pkg import thing\n")
    return list(build_graph(root).successors("consumer"))


@pytest.mark.parametrize(
    "init,expected",
    [
        ("def thing():\n    from .impl import thing\n    return thing()\n", "pkg"),
        ("from .other import thing\n\n\ndef load():\n    from .impl import thing\n", "pkg.other"),
        ("def __getattr__(name):\n    from .impl import thing\n    return thing\n", "pkg.impl"),
        (
            "thing = None\ndef _load():\n    global thing\n    from .impl import thing\n_load()\n",
            "pkg.impl",
        ),
        (
            "TYPE_CHECKING = False\nif TYPE_CHECKING:\n    def thing(): ...\n"
            "def __getattr__(name):\n    from .impl import thing\n    return thing\n",
            "pkg.impl",
        ),
    ],
    ids=[
        "a-def-that-imports-its-body",
        "a-runtime-import-wins",
        "a-lazy-getattr",
        "a-global-loader",
        "a-type-checking-stub",
    ],
)
def test_the_name_is_read_where_it_is_bound(tmp_path: Path, init: str, expected: str):
    assert _successors(tmp_path, init) == [expected]
