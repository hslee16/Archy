"""The names each import edge carries (#1720), against what the source text says.

`tests.hegel_support.projects` has no re-exports, so this file builds its own
project: `app` re-exports from `app.lib`, which re-exports from `app.lib.impl`.
The expected answer is written beside each statement, so nothing is resolved by
the code under test.
"""

from __future__ import annotations

import tempfile
from collections import Counter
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


def test_every_edge_carries_the_names_its_statements_take() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=80)
    def run(tc: hegel.TestCase) -> None:
        drawn = tc.draw(gs.lists(gs.sampled_from(STATEMENTS), min_size=1, max_size=5))
        deferred = [tc.draw(gs.booleans()) for _ in drawn]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, text in {**PACKAGE_FILES, "app/user.py": _source(drawn, deferred)}.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text)
            graph = build_graph(root)

        expected = _expected(drawn)
        actual = {t: graph.edges["app.user", t].get("names") for t in graph.successors("app.user")}
        assert actual == expected

        for text, _ in drawn:
            seen[text] += 1
        for target, names in expected.items():
            statements = [pairs for _, pairs in drawn if any(t == target for t, _ in pairs)]
            merged = len(statements) > 1
            partly_known = any(n for pairs in statements for t, n in pairs if t == target)
            seen["merged, known"] += merged and names is not None
            seen["merged, one unknown"] += merged and names is None and partly_known

    run()
    assert all(seen[text] for text, _ in STATEMENTS), seen
    assert seen["merged, known"] and seen["merged, one unknown"], seen
