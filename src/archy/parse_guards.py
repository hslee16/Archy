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

from collections.abc import Callable, Iterable

from tree_sitter import Node

_FLAG = "TYPE_CHECKING"
_HOMES = ("typing", "typing_extensions")


class Guards:
    """The spellings one file gives the flag, and the branches they switch off."""

    def __init__(self, spellings: frozenset[str], source: bytes) -> None:
        self._spellings = spellings
        self._source = source

    def cover(self, node: Node) -> bool:
        """Whether `node` sits in a branch that never runs.

        A `def` in such a branch is never made, so its body never runs either.
        """
        child, parent = node, node.parent
        while parent is not None:
            if self.switch_off(parent, child):
                return True
            child, parent = parent, parent.parent
        return False

    def switch_off(self, parent: Node, child: Node) -> bool:
        """Whether `child` is a branch of `parent` that never runs."""
        if parent.type == "else_clause":
            return self._taken_before(parent)
        if parent.type not in ("if_statement", "elif_clause"):
            return False
        if child != parent.child_by_field_name("consequence"):
            return False
        return self._never(parent.child_by_field_name("condition")) or self._taken_before(parent)

    def _taken_before(self, clause: Node) -> bool:
        """Whether a test above `clause` in its `if` is always true, so it is never reached."""
        owner = clause.parent
        if owner is None:
            return False
        # A loop or a `try` has an `else` too: only `while` has a test, and its
        # `else` is not reached either while that test is always true.
        above = [owner]
        for other in owner.children_by_field_name("alternative"):
            if other == clause:
                break
            above.append(other)
        return any(self._always(branch.child_by_field_name("condition")) for branch in above)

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


def guards_of(imports: Iterable[Node], source: bytes) -> Guards:
    """The guards of a file, given its import statements."""
    spellings = {_FLAG, *(f"{home}.{_FLAG}" for home in _HOMES)}
    for statement in imports:
        spellings.update(_renamed_flags(statement, source))
    return Guards(frozenset(spellings), source)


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
