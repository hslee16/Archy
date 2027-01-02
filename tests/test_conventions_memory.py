"""The census keeps no function body once it has read what it needs from it (#1986)."""

from __future__ import annotations

import ast

from archy.conventions_collect import _collect

_SOURCE = """
import sys


class Base:
    def check(self, strict):
        if strict:
            sys.exit(1)


def outer():
    Base = object

    class Local(Base):
        def run(self):
            sys.exit(2)

    return Local
"""


def test_function_bodies_are_dropped_after_their_facts_are_read() -> None:
    facts = _collect(ast.parse(_SOURCE), "pkg.mod")

    # The fixture has functions at every depth, so an empty list would mean
    # it stopped reaching the code.
    assert sorted(fn.name for fn in facts.all_functions) == ["check", "outer", "run"]
    assert [fn.body for fn in facts.all_functions] == [[], [], []]
    # Read before the bodies went: both exits, and the local `Base` that
    # `Local` inherits from in place of the module's class.
    assert sorted((g.function, g.control) for g in facts.exits) == [
        ("check", "param:strict"),
        ("run", "hardcoded"),
    ]
    (local,) = facts.shadows.items()
    assert (local[0][0], list(local[1])) == ("Local", ["Base"])
