"""Which branches of a file run only for a type checker.

`TYPE_CHECKING` is false when the program runs, so the body of
`if TYPE_CHECKING:` never does, and an import there is not a runtime
dependency (#520). The flag has more spellings than that one (#1827):
`typing_extensions.TYPE_CHECKING`, a renamed module (`import typing as t`),
a renamed flag (`from typing import TYPE_CHECKING as TC`), parentheses, and
an `and`. A branch is also dead when a test above it in the same `if` is
always true: the `else:` of `if not TYPE_CHECKING:`.

Unsure answers "it runs", so a doubtful import still counts.

archy:owns        Guards, guards_of
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator

from tree_sitter import Node, Query, QueryCursor

from archy.complexity import PY_LANGUAGE

_FLAG = "TYPE_CHECKING"
_HOMES = ("typing", "typing_extensions")
_IFS = Query(PY_LANGUAGE, "(if_statement) @if")


class Guards:
    """The spellings one file gives the flag, and the branches they switch off."""

    def __init__(self, spellings: frozenset[str], source: bytes, root: Node) -> None:
        self._spellings = spellings
        self._source = source
        # Found once: asking each call's ancestors would cost its depth each time.
        ifs = QueryCursor(_IFS).captures(root).get("if", [])
        self._starts, self._ends = _spans(part for found in ifs for part in self._dead(found))

    def cover(self, node: Node) -> bool:
        """Whether `node` sits in a branch that never runs.

        A `def` in such a branch is never made, so its body never runs either.
        """
        at = bisect_right(self._starts, node.start_byte) - 1
        return at >= 0 and node.end_byte <= self._ends[at]

    def _dead(self, statement: Node) -> Iterator[Node]:
        """The branches of one `if` that never run."""
        skipped = False  # a test above is always true, so nothing below it is reached
        for branch in (statement, *statement.children_by_field_name("alternative")):
            test = branch.child_by_field_name("condition")
            if skipped or self._never(test):
                yield from _body(branch)
            skipped = skipped or self._always(test)

    def _never(self, test: Node | None) -> bool:
        """Whether `test` is false whenever the program runs."""
        if test is None:
            return False
        if test.type in _COMPOUND:
            return self._compound(test, self._never, self._always, "and")
        return _text(test, self._source) in self._spellings

    def _always(self, test: Node | None) -> bool:
        """Whether `test` is true whenever the program runs."""
        if test is None or test.type not in _COMPOUND:
            return False
        return self._compound(test, self._always, self._never, "or")

    def _compound(
        self,
        test: Node,
        same: Callable[[Node | None], bool],
        opposite: Callable[[Node | None], bool],
        one_side_decides: str,
    ) -> bool:
        if test.type == "parenthesized_expression":
            return same(next(iter(test.named_children), None))
        if test.type == "not_operator":
            return opposite(test.child_by_field_name("argument"))
        sides = [same(test.child_by_field_name(side)) for side in ("left", "right")]
        operator = test.child_by_field_name("operator")
        if operator is not None and operator.type == one_side_decides:
            return any(sides)
        return all(sides)


_COMPOUND = ("parenthesized_expression", "not_operator", "boolean_operator")


def _body(branch: Node) -> list[Node]:
    """What a branch of an `if` runs: an `else` clause whole, or the block under a test."""
    if branch.type == "else_clause":
        return [branch]
    body = branch.child_by_field_name("consequence")
    return [] if body is None else [body]


def _spans(parts: Iterable[Node]) -> tuple[list[int], list[int]]:
    """The byte ranges of `parts` as starts and ends, one inside another dropped."""
    starts: list[int] = []
    ends: list[int] = []
    for part in sorted(parts, key=lambda part: part.start_byte):
        if not ends or part.start_byte >= ends[-1]:
            starts.append(part.start_byte)
            ends.append(part.end_byte)
    return starts, ends


def guards_of(root: Node, imports: Iterable[Node], source: bytes) -> Guards:
    """The guards of the file parsed to `root`, given its import statements."""
    spellings = {_FLAG, *(f"{home}.{_FLAG}" for home in _HOMES)}
    for statement in imports:
        spellings.update(_renamed_flags(statement, source))
    return Guards(frozenset(spellings), source, root)


def _renamed_flags(statement: Node, source: bytes) -> Iterable[str]:
    """What `import typing as t` or `from typing import TYPE_CHECKING as TC` call the flag."""
    home = statement.child_by_field_name("module_name")
    for renamed in statement.named_children:
        if renamed.type != "aliased_import":
            continue
        name, alias = (
            _text(renamed.child_by_field_name(field), source) for field in ("name", "alias")
        )
        if home is None and name in _HOMES:
            yield f"{alias}.{_FLAG}"
        elif _text(home, source) in _HOMES and name == _FLAG:
            yield alias


def _text(node: Node | None, source: bytes) -> str:
    if node is None:
        return ""
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
