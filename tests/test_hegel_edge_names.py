"""The names each import edge carries (#1720), against what the source text says.

`tests.hegel_support.projects` has no re-exports, so this file builds its own
project: `app` re-exports from `app.lib`, which re-exports from `app.lib.impl`.
The expected answer is written beside each statement, so nothing is resolved by
the code under test.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs

from archy.graph import build_graph
from tests.hegel_support import hegel_test

LIB = "app.lib"
IMPL = "app.lib.impl"

PACKAGE_FILES = {
    "app/__init__.py": "from app.lib import g0 as h0\n",
    # One absolute and one relative re-export, one aliased and one not.
    "app/lib/__init__.py": ("from app.lib.impl import f0 as g0\nfrom .impl import f1\nOWN = 1\n"),
    "app/lib/impl.py": "f0 = f1 = f2 = 0\n",
}

# Each statement with the (target, name) pairs it takes. A name of None means the
# names used cannot be known from the statement.
STATEMENTS: tuple[tuple[str, tuple[tuple[str, str | None], ...]], ...] = (
    ("import app.lib.impl", ((IMPL, None),)),
    ("import app.lib.impl as impl_alias", ((IMPL, None),)),
    ("import app.lib", ((LIB, None),)),
    ("from app.lib.impl import *", ((IMPL, None),)),
    ("from app.lib.impl import f2", ((IMPL, "f2"),)),
    ("from app.lib.impl import f0 as z, f2", ((IMPL, "f0"), (IMPL, "f2"))),
    ("from app.lib import g0", ((IMPL, "f0"),)),
    ("from app.lib import g0 as z", ((IMPL, "f0"),)),
    ("from .lib import f1", ((IMPL, "f1"),)),
    ("from app import h0", ((IMPL, "f0"),)),
    ("from app.lib import OWN", ((LIB, "OWN"),)),
    ("from app.lib import impl", ((IMPL, None),)),
    ("from app import lib", ((LIB, None),)),
    ("from app.lib import g0, OWN, impl", ((IMPL, "f0"), (LIB, "OWN"), (IMPL, None))),
    ("from app.lib import g0, OWN", ((IMPL, "f0"), (LIB, "OWN"))),
    ("import os", (("os", None),)),
    ("from os import getcwd", (("os", "getcwd"),)),
    ("from os.path import join, sep as s", (("os", "path.join"), ("os", "path.sep"))),
    ("from requests.adapters import HTTPAdapter", (("requests", "adapters.HTTPAdapter"),)),
)


def _expected(statements) -> dict[str, tuple[str, ...] | None]:
    taken: dict[str, set[str | None]] = {}
    for _, pairs in statements:
        for target, name in pairs:
            taken.setdefault(target, set()).add(name)
    return {
        target: None if None in names else tuple(sorted(n for n in names if n is not None))
        for target, names in taken.items()
    }


def _source(statements, deferred: list[bool]) -> str:
    lines = []
    for i, ((text, _), inside) in enumerate(zip(statements, deferred, strict=True)):
        lines.append(f"def load{i}():\n    {text}" if inside else text)
    return "\n".join(lines) + "\n"


def _merge_shapes(statements, expected) -> set[str]:
    """Whether two statements met on one edge, and with what result."""
    shapes = set()
    for target, names in expected.items():
        if _statements_on(statements, target) < 2:
            continue
        on_edge = [n for _, pairs in statements for t, n in pairs if t == target]
        if names is not None:
            shapes.add("merged, known")
        elif any(on_edge):
            shapes.add("merged, one unknown")
    return shapes


def _statements_on(statements, target: str) -> int:
    return sum(any(t == target for t, _ in pairs) for _, pairs in statements)


def _names_on_edges(source: str) -> dict[str, tuple[str, ...] | None]:
    """What `build_graph` puts on each edge out of `app/user.py`."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, text in {**PACKAGE_FILES, "app/user.py": source}.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text)
        graph = build_graph(root)
    return {t: graph.edges["app.user", t].get("names") for t in graph.successors("app.user")}


def test_every_edge_carries_the_names_its_statements_take() -> None:
    seen: set[str] = set()

    @hegel_test(test_cases=80)
    def run(tc: hegel.TestCase) -> None:
        drawn = tc.draw(gs.lists(gs.sampled_from(STATEMENTS), min_size=1, max_size=5))
        deferred = [tc.draw(gs.booleans()) for _ in drawn]
        expected = _expected(drawn)
        assert _names_on_edges(_source(drawn, deferred)) == expected
        seen.update(text for text, _ in drawn)
        seen.update(_merge_shapes(drawn, expected))

    run()
    assert seen == {*(text for text, _ in STATEMENTS), "merged, known", "merged, one unknown"}
