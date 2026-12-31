"""A copy of a submodule taken before its name is rebound (#1933)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.graph import build_graph


def test_the_copy_is_the_submodule_it_was_taken_from(tmp_path: Path):
    files = {
        "pkg/__init__.py": "from . import mapper as mapperlib\nfrom ._ctor import _fn as mapper\n",
        "pkg/mapper.py": "class Mapper: pass\n",
        "pkg/_ctor.py": "from . import mapperlib\ndef _fn(): pass\n",
        "pkg/user.py": "from . import mapperlib\n",
        "app/__init__.py": "",
        "app/main.py": "from pkg import mapperlib\nfrom pkg import mapper\n",
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)

    graph = build_graph(tmp_path)

    assert list(graph.successors("pkg.user")) == ["pkg.mapper"]
    assert list(graph.successors("pkg._ctor")) == ["pkg.mapper"]
    assert set(graph.successors("app.main")) == {"pkg.mapper", "pkg._ctor"}


_COPY = "from . import thing as t"


@pytest.mark.parametrize(
    "init",
    [
        f"from .a import thing; {_COPY}\n",
        f"def later():\n    {_COPY}\n\n\nfrom .a import thing\n",
        f"from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    {_COPY}\nfrom .a import thing\n",
        f"from .a import thing\n{_COPY}\nfrom .b import thing\ndef later():\n    {_COPY}\n",
    ],
    ids=["same-line", "in-a-function", "type-checking", "a-later-copy-that-does-not-run"],
)
def test_the_copy_is_what_python_binds(tmp_path: Path, init: str):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text(init)
    (tmp_path / "pkg" / "a.py").write_text("def thing(): pass\n")
    (tmp_path / "pkg" / "b.py").write_text("def thing(): pass\n")
    (tmp_path / "consumer.py").write_text("from pkg import t\n")

    assert list(build_graph(tmp_path).successors("consumer")) == ["pkg.a"]
