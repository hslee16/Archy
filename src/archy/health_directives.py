"""`# archy: disable=<smell>` comments for `archy health` (#873, phase 1).

One directive per comment line, on the lines directly above a function (its
decorators included). The smell is spelled as the report spells it, whole, because
two smells contain commas. A suppression is never silent: the report lists every
suppressed finding, a directive that suppresses nothing is named, and a smell name
that matches none is an error naming the nearest ones, where CodeScene ignores a
misspelled directive.

archy:owns        Directive, DirectiveError, directives_above, stray_directives
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Collection

from pydantic import BaseModel, ConfigDict

_DIRECTIVE = re.compile(r"^\s*#\s*archy:\s*disable\s*=\s*(\S.*?)\s*$")


class DirectiveError(ValueError):
    """A directive that names no smell: a refusal, never a comment to skip over."""


class Directive(BaseModel):
    """One disable comment: the line it is on and the smell it names."""

    model_config = ConfigDict(frozen=True)

    line: int
    smell: str


def _smell_in(text: str) -> str | None:
    match = _DIRECTIVE.match(text)
    return match.group(1) if match else None


def directives_above(
    start: int, lines: list[str], known: Collection[str], path: str
) -> list[Directive]:
    """The directives on the comment lines directly above line `start` (1-based).

    Raises DirectiveError for a smell name not in `known`, with the nearest names.
    """
    found: list[Directive] = []
    index = start - 2
    while index >= 0 and (smell := _smell_in(lines[index])) is not None:
        if smell not in known:
            near = difflib.get_close_matches(smell, known, n=3, cutoff=0.5)
            hint = (
                f"did you mean {', '.join(repr(n) for n in near)}?"
                if near
                else (f"known smells: {', '.join(sorted(known))}")
            )
            raise DirectiveError(
                f"{path}:{index + 1}: unknown smell {smell!r} in an archy directive; {hint}"
            )
        found.append(Directive(line=index + 1, smell=smell))
        index -= 1
    return found[::-1]


def stray_directives(lines: list[str], used: Collection[int]) -> list[int]:
    """Lines (1-based) holding a directive that sits above no function, so it does nothing."""
    return [n for n, text in enumerate(lines, 1) if n not in used and _smell_in(text) is not None]
